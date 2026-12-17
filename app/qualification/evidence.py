import json
import re
from dataclasses import dataclass
from datetime import date

from pydantic import ValidationError

from app.qualification.context import REFERENCE_MARKER, QualificationContext
from app.qualification.numbers import (
    BUDGET_CUE,
    BUDGET_UNKNOWN,
    normalized,
    read_budget,
    read_timeline,
)
from app.qualification.schema import BUSINESS_FIELDS, Qualification, Timeline
from app.safety import QUOTED, detect_safety

CLAUSE = re.compile(r"[!?;\n।]+|\.(?=\s|$)|,(?=\s)|\[(?:email|phone|url|secret)_ref\]")
CORRECTION = re.compile(
    r"^\s*(?:actually|correction|instead|update)\b|\b(?:revised budget|updated budget|budget is now)\b"
    r"|(?:सुधार|बजट अब|दुरुस्ती|बजेट आता|aata budget|ab budget)"
)
NEED = re.compile(
    r"\b(?:(?:i|we) (?:need|want)(?: to (?:buy|build|purchase))?|(?:i|we) (?:plan|intend) to (?:buy|purchase)|(?:i am|we are) (?:exploring|considering))\s+(.+)"
    r"|(?:मुझे|हमें|मला|आम्हाला)\s+(.+?)\s*(?:चाहिए|हवे आहे|हवी आहे|पाहिजे|खरीदना है|खरेदी करायचे आहे)"
    r"|\b(?:mujhe|hume|mala|amhala)\s+(.+?)\s+(?:chahiye|pahije|have aahe)\b",
    re.IGNORECASE,
)
COMPANY = re.compile(
    r"\b(?:(?:my|our) company (?:is(?: called)?|name is)|i work at|we are from)\s+(.+)"
    r"|(?:मेरी कंपनी का नाम|हमारी कंपनी का नाम|माझ्या कंपनीचे नाव|आमच्या कंपनीचे नाव)\s+(.+?)\s*(?:है|आहे|$)"
    r"|\b(?:meri company ka naam|majhya company che nav)\s+(.+?)\s*(?:hai|aahe|$)",
    re.IGNORECASE,
)
LOCATION = re.compile(
    r"\b(?:based in|located in|i live in|we operate in)\s+(.+)"
    r"|(?:हम|मैं|आम्ही|मी)\s+(.+?)\s+(?:में हैं|में हूँ|मध्ये आहोत|मध्ये आहे)"
    r"|\b(?:hum|main|amhi|mi)\s+(.+?)\s+(?:mein hain|mein hoon|madhe aahot|madhe aahe)",
    re.IGNORECASE,
)
NON_AUTHORITY = re.compile(
    r"\b(?:not (?:the |an? )?(?:owner|decision[ -]maker|approver)|my manager (?:approves|decides))\b"
    r"|(?:मालिक नहीं|मालक नाही|निर्णय नहीं|निर्णय घेत नाही)"
)
RECOMMENDER = re.compile(
    r"\b(?:i can recommend|i recommend|i am (?:a |the )?recommender)\b|(?:मैं सिफारिश|मी शिफारस)"
)
OWNER = re.compile(
    r"\b(?:i own|i(?: am|'m) (?:the |an? )?(?:owner|decision[ -]maker|approver)|i (?:make the decision|approve purchases))\b"
    r"|(?:मैं|हम)\s+(?:कंपनी का )?(?:मालिक|निर्णय लेने वाला)"
    r"|(?:मी|आम्ही)\s+(?:कंपनीचा )?(?:मालक|निर्णय घेणारा)"
    r"|\b(?:main malik hoon|mi malak aahe|main faisla karta hoon)\b"
)
NON_BUYER = re.compile(
    r"\b(?:not (?:buying|looking to buy|interested in buying)|free (?:python )?(?:lessons|training)|for research only)\b"
    r"|(?:खरीदना नहीं|खरेदी करायची नाही|केवल मुफ्त|फक्त मोफत)"
)
PURCHASE = re.compile(
    r"\b(?:i|we) (?:want|need|plan|intend) to (?:buy|purchase)\b"
    r"|\b(?:send (?:me |us )?a (?:quote|proposal)|request (?:a |an )?(?:quote|proposal|consultation))\b"
    r"|(?:खरीदना है|खरीदना चाहता|खरेदी करायचे आहे|खरेदी करायची आहे)"
    r"|\b(?:kharidna hai|kharedi karayche aahe)\b"
)
EXPLORING = re.compile(
    r"\b(?:exploring|evaluating|considering|looking (?:at|for)|just browsing|compare options)\b"
    r"|(?:विकल्प देख|पर्याय पाह)"
)
NON_PROJECT_NEED = re.compile(
    r"^(?:it|that|this)(?:\s|$)|^(?:to\s+)?(?:talk|speak|connect)\s+(?:to|with)\b"
    r"|^(?:to\s+)?(?:complain|unsubscribe|opt out)\b|^(?:a\s+)?(?:human|real person|human agent)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Candidate:
    turn_id: str
    quote: str
    value: object
    correction: bool


class InvalidEvidence(ValueError):
    def __init__(self, code: str, details: tuple[str, ...] = ()):
        self.code = code
        self.details = details
        super().__init__(code)


def schema_codes(exc: ValidationError) -> tuple[str, ...]:
    codes = []
    for err in exc.errors(include_url=False):
        msg = str(err.get("msg", "")).casefold()
        err_type = str(err.get("type", ""))
        if "inconsistent missing fields" in msg:
            codes.append("missing_fields_mismatch")
        elif "conflicting fields" in msg:
            codes.append("conflict_fields_not_null")
        elif "inverted" in msg:
            codes.append("inverted_bounds")
        elif "known budget needs a bound" in msg:
            codes.append("budget_bounds_empty")
        elif err_type == "extra_forbidden":
            codes.append("extra_fields_forbidden")
        elif err_type:
            codes.append(f"schema_{err_type}")
    return tuple(dict.fromkeys(codes))


def clauses(text: str):
    unquoted = QUOTED.sub(lambda match: " " * len(match[0]), text)
    start = 0
    for separator in CLAUSE.finditer(unquoted):
        yield text[start : separator.start()]
        start = separator.end()
    yield text[start:]


def detect_language(text: str) -> str:
    text = normalized(text)
    marathi = re.search(r"मला|आहे|पाहिजे|खरेदी|मालक|आम्ही|दिवस", text)
    hindi = re.search(r"मुझे|चाहिए|खरीद|मालिक|हूँ|हैं|दिनों", text)
    roman_marathi = re.search(r"\b(?:mala|pahije|aahe|divsat|kharedi)\b", text)
    roman_hindi = re.search(r"\b(?:mujhe|chahiye|hoon|kharidna)\b|\bdin mein\b", text)
    hints = [
        language
        for language, match in (
            ("mr", marathi),
            ("hi", hindi),
            ("mr-Latn", roman_marathi),
            ("hi-Latn", roman_hindi),
        )
        if match
    ]
    if len(hints) > 1:
        return "mixed"
    if hints:
        return hints[0]
    if re.search(r"[\u0900-\u097f]", text):
        return "und"
    return "en" if re.search(r"[a-z]{2,}", text) else "und"


def captures(pattern: re.Pattern, text: str) -> str | None:
    match = pattern.search(text)
    if match is None:
        return None
    value = next(group for group in match.groups() if group is not None).strip(" .,!?।")
    if not value or len(value) > 240 or REFERENCE_MARKER.search(value):
        return None
    return value


def recognize_clause(quote: str, reference: date) -> dict:
    text = QUOTED.sub(lambda match: " " * len(match[0]), quote).strip()
    norm = normalized(text)
    result = {}
    for field, pattern in (
        ("need", NEED),
        ("company", COMPANY),
        ("location", LOCATION),
    ):
        value = captures(pattern, text)
        if value and not (field == "need" and NON_PROJECT_NEED.search(value)):
            result[field] = value
    budget = read_budget(text)
    if budget is not None or (BUDGET_CUE.search(norm) and BUDGET_UNKNOWN.search(norm)):
        result["budget"] = budget
    timeline = read_timeline(text, reference)
    if timeline is not None:
        result["timeline"] = timeline.model_copy(update={"original": quote})
    if RECOMMENDER.search(norm):
        result["authority"] = "recommender"
    elif NON_AUTHORITY.search(norm):
        result["authority"] = "other"
    elif OWNER.search(norm):
        result["authority"] = "decision_maker"
    if NON_BUYER.search(norm):
        result["intent"] = "non_buyer"
    elif PURCHASE.search(norm):
        result["intent"] = "purchase"
    elif EXPLORING.search(norm):
        result["intent"] = "exploring"
    return result


def meaning(value: object):
    if isinstance(value, Timeline):
        vague = (
            normalized(value.original)
            if value.min_days is None and value.max_days is None
            else None
        )
        return (value.min_days, value.max_days, vague)
    if isinstance(value, str):
        return re.sub(r"^(?:an?|the)\s+", "", normalized(value).strip())
    return value


def need_summary(a: object, b: object) -> bool:
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    a, b = meaning(a), meaning(b)
    return f" {a} " in f" {b} " or f" {b} " in f" {a} "


def candidates(
    context: QualificationContext,
) -> tuple[dict[str, Candidate], dict[str, list[str]]]:
    scoped = {field: [] for field in BUSINESS_FIELDS}
    for turn in context.turns:
        correction_pending = False
        for clause in clauses(turn.text):
            quote = clause.strip()[:360]
            recognized = recognize_clause(quote, context.reference_date)
            correction = (
                bool(CORRECTION.search(normalized(quote))) or correction_pending
            )
            correction_pending = correction and not recognized
            for field, value in recognized.items():
                scoped[field].append(Candidate(turn.id, quote, value, correction))
    facts, conflicts = {}, {}
    for field, claims in scoped.items():
        start = max(
            (index for index, claim in enumerate(claims) if claim.correction), default=0
        )
        pending = []
        for claim in claims[start:]:
            equivalent = next(
                (
                    prior
                    for prior in pending
                    if meaning(prior.value) == meaning(claim.value)
                    or (field == "need" and need_summary(prior.value, claim.value))
                ),
                None,
            )
            if equivalent is None:
                pending.append(claim)
            elif field != "need" or len(str(claim.value)) >= len(str(equivalent.value)):
                pending[pending.index(equivalent)] = claim
        if len(pending) > 1:
            conflicts[field] = list(dict.fromkeys(claim.turn_id for claim in pending))
        elif pending and pending[0].value is not None:
            facts[field] = pending[0]
    return facts, conflicts


def offline_proposal(context: QualificationContext) -> Qualification:
    facts, conflicts = candidates(context)
    risk = set()
    for turn in context.turns:
        signals = detect_safety(turn.text)
        risk.update(
            "uncertain" if flag == "ambiguous_stop" else flag
            for flag in signals.review_reasons
        )
        if signals.suppress:
            risk.add("opt_out")
    fields = {
        field: {
            "turn_id": facts[field].turn_id,
            "quote": facts[field].quote,
            "value": facts[field].value,
        }
        if field in facts
        else None
        for field in BUSINESS_FIELDS
    }
    return Qualification.model_validate(
        {
            **fields,
            "language": detect_language(context.turns[-1].text)
            if context.turns
            else "und",
            "risk_flags": sorted(risk),
            "missing_fields": [
                field for field in BUSINESS_FIELDS if fields[field] is None
            ],
            "conflicts": [
                {"field": field, "turn_ids": ids} for field, ids in conflicts.items()
            ],
        }
    )


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate property")
        result[key] = value
    return result


def validate_response(raw: str, context: QualificationContext) -> Qualification:
    try:
        json.loads(raw, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError):
        raise InvalidEvidence("invalid_json") from None
    try:
        result = Qualification.model_validate_json(raw)
    except ValidationError as exc:
        raise InvalidEvidence("invalid_schema", schema_codes(exc)) from None
    semantic_facts, conflicts = candidates(context)
    if {conflict.field: set(conflict.turn_ids) for conflict in result.conflicts} != {
        field: set(turn_ids) for field, turn_ids in conflicts.items()
    }:
        raise InvalidEvidence("conflict_mismatch")

    turns = {turn.id: turn.text for turn in context.turns}
    for field in BUSINESS_FIELDS:
        evidence = getattr(result, field)
        if evidence is None:
            continue
        source = turns.get(evidence.turn_id)
        if source is None or evidence.quote not in source:
            raise InvalidEvidence("citation_mismatch")
        if REFERENCE_MARKER.search(evidence.quote):
            raise InvalidEvidence("unsupported_evidence")
        candidate = semantic_facts.get(field)
        if field in {"need", "company", "location"} and candidate is None:
            val_norm = normalized(str(evidence.value))
            quote_norm = normalized(evidence.quote)
            tokens = [t for t in re.findall(r"[\w\u0900-\u097f]{2,}", val_norm)]
            if (
                not tokens
                or not all(tok in quote_norm for tok in tokens)
                or (field == "need" and NON_PROJECT_NEED.search(str(evidence.value)))
            ):
                raise InvalidEvidence("unsupported_evidence")
            continue
        stated = recognize_clause(evidence.quote, context.reference_date).get(field)
        if (
            candidate is None
            or (candidate.correction and evidence.turn_id != candidate.turn_id)
            or meaning(stated) != meaning(evidence.value)
            or meaning(candidate.value) != meaning(evidence.value)
            or (field == "timeline" and evidence.value.original not in evidence.quote)
        ):
            raise InvalidEvidence("unsupported_evidence")
        # A positive subphrase cannot override a negation or a correction in its containing clause.
        supporting_clauses = [
            clause
            for clause in clauses(source)
            if evidence.quote.rstrip(" .!?;।,") in clause
        ]
        if not any(
            meaning(
                recognize_clause(clause.strip()[:360], context.reference_date).get(
                    field
                )
            )
            == meaning(evidence.value)
            for clause in supporting_clauses
        ):
            raise InvalidEvidence("unsupported_evidence")
    return result
