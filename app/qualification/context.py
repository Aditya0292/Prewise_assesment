import re
from dataclasses import dataclass
from datetime import date

from app.runtime import Turn

CATALOGUE = ("websites", "business software", "ERP", "AI automation", "integrations")
MAX_TURNS = 4
PRIOR_CHARS = 600
CURRENT_CHARS = 4_000
EMAIL = re.compile(r"(?i)\b[\w.!#$%&'*+/=?^_`{|}~-]+@[\w.-]+\.[a-z]{2,}\b")
URL = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>]+")
PHONE = re.compile(
    r"(?<![\w₹])(?:\+\d(?:[ .()\-]*\d){7,14}|[6-9](?:[ ()\-]*\d){9})(?![\w.])"
)
LABELLED_PHONE = re.compile(
    r"(?i)\b(?:phone|mobile|call(?: me)?|whatsapp|tel)[:\s]+(?:\+?\d[ .()\-]*){7,15}"
)
SECRET = re.compile(
    r"(?i)\b(?:bearer\s+|(?:api[_ -]?key|password|token|secret)\s*[:=]\s*)[^\s,;]+"
)
REFERENCE_MARKER = re.compile(r"\[(?:email|phone|url|secret)_ref\]")


@dataclass(frozen=True)
class QualificationContext:
    turns: tuple[Turn, ...]
    reference_date: date

    def data(self) -> dict:
        return {
            "turns": [
                {"turn_id": turn.id, "speaker": "customer", "text": turn.text}
                for turn in self.turns
            ],
            "reference_date": self.reference_date.isoformat(),
            "reference_zone": "UTC",
            "services": CATALOGUE,
            "contact_refs": sorted(
                {
                    ref
                    for turn in self.turns
                    for ref in REFERENCE_MARKER.findall(turn.text)
                }
            ),
        }


def redact_text(text: str, known_contacts: tuple[str, ...] = ()) -> str:
    text = URL.sub("[url_ref]", text)
    text = EMAIL.sub("[email_ref]", text)
    text = SECRET.sub("[secret_ref]", text)
    text = LABELLED_PHONE.sub("[phone_ref]", text)
    for contact in known_contacts:
        digits = re.sub(r"\D", "", contact) if "@" not in contact else ""
        if len(digits) >= 8:
            forms = (
                [digits, digits[2:]]
                if len(digits) == 12 and digits.startswith("91")
                else [digits]
            )
            for phone in forms:
                spaced = r"[ .()\-]*".join(re.escape(digit) for digit in phone)
                text = re.sub(rf"(?<!\d)\+?{spaced}(?!\d)", "[phone_ref]", text)
    return PHONE.sub("[phone_ref]", text)


def scoped_context(
    turns: tuple[Turn, ...], reference_date: date, known_contacts: tuple[str, ...] = ()
) -> QualificationContext:
    selected = turns[-MAX_TURNS:]
    scoped = tuple(
        Turn(
            turn.id,
            redact_text(turn.text, known_contacts)[
                : CURRENT_CHARS if index == len(selected) - 1 else PRIOR_CHARS
            ],
        )
        for index, turn in enumerate(selected)
    )
    return QualificationContext(scoped, reference_date)
