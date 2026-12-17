import re
from datetime import date
from decimal import Decimal
from unicodedata import decimal, normalize

from app.qualification.schema import Budget, Timeline

NUMBER = r"(?:\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?"
UNITS = {
    "k": 1_000,
    "thousand": 1_000,
    "हजार": 1_000,
    "हज़ार": 1_000,
    "lakh": 100_000,
    "lac": 100_000,
    "lakhs": 100_000,
    "lacs": 100_000,
    "लाख": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "करोड़": 10_000_000,
    "करोड": 10_000_000,
    "कोटी": 10_000_000,
}
CURRENCIES = {
    "INR": r"₹|\binr\b|\brs\.?(?![a-z])|रुपये|रुपए|रुपयांच",
    "USD": r"us\$|\busd\b|\b(?:us|u\.s\.) dollars\b",
    "EUR": r"€|\beur\b|\beuros?\b",
    "GBP": r"£|\bgbp\b|\b(?:uk|british) pounds\b",
}
CURRENCY_TOKEN = r"(?:₹|us\$|\$|€|£|inr\b|usd\b|eur\b|gbp\b|rs\.?)"
UNIT_TOKEN = "|".join(sorted(UNITS, key=len, reverse=True))
RANGE = r"(?:[–—-]|\b(?:to|and|se|te)\b|से|ते)"


def amount_pattern(side: str) -> str:
    return (
        rf"(?:{CURRENCY_TOKEN}\s*)?(?P<n{side}>{NUMBER})"
        rf"(?:\s*(?P<u{side}>{UNIT_TOKEN})(?![a-z]))?"
    )


AMOUNT = re.compile(
    rf"(?<![\w.,\-–—]){amount_pattern('1')}(?:\s*{RANGE}\s*{amount_pattern('2')})?(?!\d|[.,]\d)"
)
BUDGET_CUE = re.compile(
    r"\bbudget\b|बजट|बजेट|\b(?:can spend|can pay|spending limit|maximum spend)\b"
)
BUDGET_UNKNOWN = re.compile(
    r"\b(?:no budget|not (?:yet )?(?:decided|set|fixed|approved)|unknown|undecided|"
    r"nahi (?:hai|hua)|nahi (?:tay|fix)|budget nahi|not (?:my|our|the) budget|"
    r"(?:only|just) (?:an? )?(?:quote|example))\b"
    r"|\bbudget\s+(?:is\s+)?not\b(?!\s+(?:more|less) than)"
    r"|(?:तय नहीं|निश्चित नहीं|ठरले[लं]? नाही|बजेट नाही|बजट नहीं)"
)
UPPER = re.compile(
    r"\b(?:up to|at most|max(?:imum)?|ceiling|no more than|tak|paryant)\b|तक|पर्यंत"
)
LOWER = re.compile(
    r"\b(?:at least|starting (?:at|from)|minimum|no less than)\b|कम से कम|किमान"
)

DAY_UNITS = {
    "day": 1,
    "days": 1,
    "din": 1,
    "divas": 1,
    "divsat": 1,
    "दिन": 1,
    "दिनों": 1,
    "दिवस": 1,
    "दिवसांत": 1,
    "दिवसात": 1,
    "दिवसांमध्ये": 1,
    "week": 7,
    "weeks": 7,
    "hafta": 7,
    "hafte": 7,
    "हफ्ते": 7,
    "सप्ताह": 7,
    "आठवडा": 7,
    "आठवडे": 7,
    "आठवड्यांत": 7,
    "month": 30,
    "months": 30,
    "mahine": 30,
    "महीने": 30,
    "महिने": 30,
    "महिन्यांत": 30,
}
DAY_TOKEN = "|".join(sorted(DAY_UNITS, key=len, reverse=True))
DURATION = re.compile(
    rf"(?<![\w.,-])(\d{{1,4}})(?:\s*{RANGE}\s*(\d{{1,4}}))?\s*({DAY_TOKEN})(?!\w)"
)
TIME_CUE = re.compile(
    r"\b(?:in|within|by|start|deadline|ready|need it|timeline|mein|shuru|pahije)\b"
    r"|(?:अंदर|भीतर|शुरू|चाहिए|करना है|आत|दिवसांत|दिवसात|हवे आहे|पाहिजे|सुरू)"
)
TIME_NEGATED = re.compile(
    r"\b(?:not|do not|don['’]t|will not|won['’]t)\s+"
    r"(?:(?:need(?: it)?|start(?:ing)?)\s+)?(?:in|within|by|ready|starting)\b"
    r"|(?:शुरू नहीं|सुरू नाही)"
)
VAGUE = re.compile(r"\b(?:soon|next quarter|next year|later this year)\b|लवकरच|जल्द")
IMMEDIATE = re.compile(r"\b(?:asap|immediately|today|right away)\b|तुरंत|तात्काळ|आजच")


def normalized(text: str) -> str:
    return "".join(
        str(decimal(char)) if char.isdecimal() else char
        for char in normalize("NFKC", text).casefold()
    )


def read_budget(value: str) -> Budget | None:
    text = normalized(value)
    if not BUDGET_CUE.search(text) or BUDGET_UNKNOWN.search(text):
        return None
    currencies = [
        currency for currency, pattern in CURRENCIES.items() if re.search(pattern, text)
    ]
    matches = list(AMOUNT.finditer(text))
    if len(matches) != 1 or len(currencies) > 1:
        return None
    match = matches[0]
    first = Decimal(match["n1"].replace(",", ""))
    last = Decimal(match["n2"].replace(",", "")) if match["n2"] else None
    unit1, unit2 = match["u1"], match["u2"]
    if last is not None:
        # In "2–3 lakh" the shared suffix applies twice. A large bare amount is already absolute.
        first *= UNITS.get(unit1 or (unit2 if first < 1000 else ""), 1)
        last *= UNITS.get(unit2 or (unit1 if last < 1000 else ""), 1)
        minimum, maximum = first, last
    elif UPPER.search(text):
        minimum, maximum = None, first * UNITS.get(unit1, 1)
    elif LOWER.search(text):
        minimum, maximum = first * UNITS.get(unit1, 1), None
    else:
        minimum = maximum = first * UNITS.get(unit1, 1)
    if (minimum is not None and minimum > 10**12) or (
        maximum is not None and maximum > 10**12
    ):
        return None
    if minimum is not None and maximum is not None and minimum > maximum:
        return None
    return Budget(
        currency=currencies[0] if currencies else None,
        min_amount=minimum,
        max_amount=maximum,
    )


def read_timeline(value: str, reference: date) -> Timeline | None:
    text = normalized(value)
    if not TIME_CUE.search(text) or TIME_NEGATED.search(text):
        return None
    iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    duration = DURATION.search(text)
    if iso:
        try:
            delta = (date.fromisoformat(iso[1]) - reference).days
        except ValueError:
            return None
        minimum, maximum = (None if re.search(r"\bby\b", text) else delta), delta
    elif duration:
        first, last, unit = duration.groups()
        minimum = int(first) * DAY_UNITS[unit]
        maximum = int(last or first) * DAY_UNITS[unit]
        if last is None and re.search(r"\b(?:within|up to)\b|(?:अंदर|भीतर|आत)", text):
            minimum = None
    elif IMMEDIATE.search(text):
        minimum = maximum = 0
    elif VAGUE.search(text):
        minimum = maximum = None
    else:
        return None
    if minimum is not None and not 0 <= minimum <= 3650:
        return None
    if maximum is not None and (
        not 0 <= maximum <= 3650 or (minimum is not None and minimum > maximum)
    ):
        return None
    return Timeline(min_days=minimum, max_days=maximum, original=value)
