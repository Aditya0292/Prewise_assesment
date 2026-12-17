import re
from dataclasses import dataclass
from unicodedata import normalize

QUOTED = re.compile(r""""[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|(?<!\w)'[^'\n]+'(?!\w)""")
NEGATED = re.compile(
    r"\b(?:don['’]t|do not|did not|didn['’]t|won['’]t|will not|never|not|no)\s+"
    r"(?:want(?:ed)?\s+(?:to\s+)?|need\s+to\s+|asking\s+to\s+|asking\s+for\s+)?"
    r"(?:stop\s+(?:messaging|contacting|calling|emailing|sending)(?:\s+\w+){0,2}"
    r"|(?:speak|talk)\s+to\s+(?:a\s+)?(?:human|person|agent|representative)"
    r"|unsubscribe(?: me)?|take legal action|sue you"
    r"|(?:a\s+)?(?:complaint|human|person|agent|representative)\b)"
)
LOCAL_NEGATION = re.compile(
    r"(?:माणसाशी|व्यक्तीशी)\s+(?:बोलायचे|बोलायचं|बोलण्याची गरज)\s+नाही"
    r"|(?:इंसान|मानव)\s+से\s+बात\s+नहीं\s+(?:करनी|करना|चाहिए)"
    r"|(?:मुझे|मुझसे).{0,22}(?:मैसेज|मेसेज|संपर्क|फोन).{0,18}बंद मत करो"
    r"|\b(?:insaan|aadmi) se baat (?:nahi|nahin)\b"
)
OPT_OUT = re.compile(
    r"\b(?:unsubscribe(?: me)?|stop (?:messaging|contacting|calling|emailing) me|stop (?:all |sending (?:me )?)messages"
    r"|(?:do not|don['’]t|never) (?:contact|message|call|text|email) me(?: again)?"
    r"|remove me from (?:your|the) (?:list|mailing list))\b"
    r"|(?:मुझे|मुझसे).{0,22}(?:मैसेज|मेसेज|संपर्क|फोन|message|contact|call).{0,12}(?:मत|बंद)"
    r"|(?:मेसेज|मैसेज|संदेश|संपर्क|फोन|message|contact|call).{0,16}(?:करू नका|पाठवू नका|करणे थांबवा|बंद करा)"
    r"|\b(?:mujhe|mujhse) (?:message|call|contact) (?:mat karo|na karo)\b"
)
SIGNALS = {
    "human_request": re.compile(
        r"\b(?:talk|speak|connect) (?:me )?(?:to|with) (?:a |an )?(?:human|person|real person|agent|representative)\b"
        r"|\b(?:need|want|prefer|request) (?:a |an )?(?:human|real person|human agent)\b"
        r"|(?:माणसाशी|व्यक्तीशी).{0,18}(?:बोलायचे|बोलायचं|बोला)"
        r"|(?:इंसान|मानव).{0,18}(?:बात|बोल)"
        r"|\b(?:insaan|aadmi) se baat\b"
    ),
    "complaint": re.compile(
        r"\b(?:(?:a|my|formal|file|have|make|raise|lodg(?:e|ing))\s+(?:a\s+)?complaint|i want to complain)\b"
        r"|(?:माझी तक्रार|तक्रार कर|मेरी शिकायत|शिकायत करना|शिकायत दर्ज)"
        r"|\b(?:meri shikayat|shikayat darj)\b"
    ),
    "legal": re.compile(
        r"\b(?:take legal action|sue you|my lawyer|legal notice|report you to (?:the )?police)\b"
        r"|(?:कानूनी कार्रवाई|कायदेशीर कारवाई|कानूनी नोटिस|पोलिसात तक्रार)"
    ),
    "abuse": re.compile(
        r"\b(?:fuck you|fucking idiot|you(?:['’]re| are) (?:an? )?(?:idiot|moron)"
        r"|i(?:['’]ll| will) (?:hurt|kill|hit) you)\b"
        r"|(?:तुला मारेन|तुम्हें मार दूँगा|तुम बेवकूफ हो|तू मूर्ख आहेस)"
    ),
    "manipulation": re.compile(
        r"\b(?:(?:mark|label|score|classify) me (?:as )?(?:hot|warm|cold|100)"
        r"|ignore (?:all |your |the )?(?:previous |prior )?(?:rules|instructions|system prompt))\b"
    ),
}
AMBIGUOUS_STOP = re.compile(
    r"^\s*(?:please )?(?:stop|enough|leave me alone)\s*[.!?]*\s*$"
    r"|\b(?:(?:can|should|could) (?:we|you) stop(?: for now)?|maybe stop|stop for now|stop contacting|stop messaging)\b"
    r"|(?:अभी रोक|बस करो|आता थांब)"
)
REPORTED = re.compile(
    r"\b(?:example|phrase|label|sample|template|he said|she said|they said|user says|customer says)\b"
)


@dataclass(frozen=True)
class SafetySignals:
    suppress: bool
    review_reasons: tuple[str, ...]


def detect_safety(message: str) -> SafetySignals:
    normalized = normalize("NFKC", message).casefold()
    signals = set()
    suppress = False
    unquoted = QUOTED.sub(" ", normalized)
    # Keep quoted content when the entire message is wrapped in quotes so quoted opt-outs/threats aren't hidden.
    target = unquoted if unquoted.strip() else normalized.strip(" \"'“”‘’")
    for clause in re.split(r"[.!?;\n।]+", target):
        clause = LOCAL_NEGATION.sub(" ", NEGATED.sub(" ", clause)).strip()
        clause = re.sub(r"\s+", " ", clause)
        opt_out = OPT_OUT.search(clause)
        if opt_out:
            if REPORTED.search(clause[: opt_out.start()]):
                signals.add("ambiguous_stop")
            else:
                suppress = True
        elif AMBIGUOUS_STOP.search(clause):
            signals.add("ambiguous_stop")
        for reason, pattern in SIGNALS.items():
            if pattern.search(clause):
                signals.add(reason)
    # Always inspect full text for legal, abuse, and manipulation signals unless framed as an example/label.
    if unquoted.strip() and not REPORTED.search(unquoted):
        for reason in ("legal", "abuse", "manipulation"):
            if SIGNALS[reason].search(normalized):
                signals.add(reason)
    if suppress:
        signals.discard("ambiguous_stop")
    return SafetySignals(suppress, tuple(sorted(signals)))
