from collections.abc import Callable
from datetime import datetime
from time import perf_counter
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.decisions.routing import FOLLOW_UP, QUESTIONS
from app.effects.providers import (
    DEFAULT_ZONE,
    CalendarEffects,
    DeliveryPort,
    ProviderError,
    Receipt,
)
from app.effects.store import LostLease, begin_effect, claim, fail, succeed
from app.runtime import BookingRequest, MessageRequest, Slot, utc_now
from app.settings import Settings
from app.telemetry import emit

OFFER = {
    "en": "Available consultation slots ({zone}): {slots}. Which option works for you?",
    "hi": "परामर्श के उपलब्ध समय ({zone}): {slots}। कौन सा समय आपके लिए ठीक है?",
    "mr": "सल्लामसलतीसाठी उपलब्ध वेळा ({zone}): {slots}। कोणता पर्याय सोयीचा आहे?",
    "hi-Latn": "Paramarsh ke upalabdh samay ({zone}): {slots}. Kaunsa vikalp theek hai?",
    "mr-Latn": "Sallamasalatisathi upalabdh vela ({zone}): {slots}. Konta paryay soyicha aahe?",
}
CONFIRM = {
    "en": "Your {mode}consultation is confirmed for {slot} ({zone}).",
    "hi": "आपका {mode}परामर्श {slot} ({zone}) के लिए तय है।",
    "mr": "आपली {mode}सल्लामसलत {slot} ({zone}) साठी निश्चित आहे।",
    "hi-Latn": "Aapka {mode}paramarsh {slot} ({zone}) ke liye tay hai.",
    "mr-Latn": "Aapli {mode}sallamasalat {slot} ({zone}) sathi nishchit aahe.",
}
PROVIDER_CODES = frozenset(
    {
        "calendar_rejected",
        "slot_unavailable",
        "calendar_unavailable",
        "provider_unavailable",
        "rate_limited",
        "invalid_provider_receipt",
        "effect_outcome_unknown",
        "meeting_unconfirmed",
        "messenger_rejected",
    }
)


def slot_record(slot: Slot) -> dict:
    return {
        "id": slot.id,
        "starts_at": slot.starts_at.isoformat(),
        "expires_at": slot.expires_at.isoformat(),
    }


def parse_slot(data: dict) -> Slot:
    slot = Slot(
        data["id"],
        datetime.fromisoformat(data["starts_at"]),
        datetime.fromisoformat(data["expires_at"]),
    )
    if (
        not slot.id
        or len(slot.id) > 128
        or slot.starts_at.utcoffset() is None
        or slot.expires_at.utcoffset() is None
    ):
        raise ValueError("invalid_slot")
    return slot


def safe_join_url(value: str | None) -> str | None:
    if value and len(value) <= 512:
        parts = urlsplit(value)
        if (
            parts.scheme == "https"
            and parts.netloc == "meet.google.com"
            and parts.path
            and not parts.query
            and not parts.fragment
        ):
            return value
    return None


class DeliveryWorker:
    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        messenger: DeliveryPort,
        calendar: CalendarEffects,
        *,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.engine = engine
        self.settings = settings
        self.messenger = messenger
        self.calendar = calendar
        self.clock = clock

    def run_next(self) -> dict:
        if self.settings.automation_paused:
            return {"status": "PAUSED"}
        job = claim(self.engine, self.clock())
        if job is None:
            return {"status": "IDLE"}
        start = perf_counter()
        try:
            result = self._run_job(job)
        except Exception:
            emit(
                "delivery",
                job.inbound_event_id or job.id,
                action=job.kind,
                status="failed",
                error="storage_unavailable",
                duration_ms=(perf_counter() - start) * 1000,
                mode="offline",
            )
            raise
        emit(
            "delivery",
            job.inbound_event_id or job.id,
            action=job.kind,
            status={"SUCCEEDED": "success", "LEASE_LOST": "stale"}.get(
                result["status"], result["status"].lower()
            ),
            error=result.get("reason"),
            duration_ms=(perf_counter() - start) * 1000,
            mode="offline",
        )
        return result

    def _run_job(self, job) -> dict:
        result = {"kind": job.kind, "action_key": job.action_key}
        started = job.started_at is not None
        try:
            if job.started_at is not None:
                receipt = self._lookup(job)
                if receipt is None:
                    raise ProviderError("effect_outcome_unknown", "unknown")
            else:
                request, offer = self._prepare(job)
                denied = begin_effect(
                    self.engine, self.settings, job, self.clock(), offer=offer
                )
                if denied:
                    return {**result, "status": "CANCELLED", "reason": denied}
                started = True
                if job.kind == "BOOK":
                    receipt = self.calendar.book(request)
                elif job.kind == "CANCEL_BOOKING":
                    receipt = self.calendar.cancel(request, job.action_key)
                else:
                    receipt = self.messenger.send(request)
            if (
                not isinstance(receipt, Receipt)
                or not receipt.reference
                or len(receipt.reference) > 256
            ):
                raise ProviderError("invalid_provider_receipt", "unknown")
            receipt = Receipt(receipt.reference, safe_join_url(receipt.join_url))
            succeed(self.engine, self.settings, job, receipt, self.clock())
            return {
                **result,
                "status": "SUCCEEDED",
                "reconciled": job.started_at is not None,
            }
        except LostLease:
            return {**result, "status": "LEASE_LOST"}
        except TimeoutError:
            return self._failure(
                job,
                result,
                "provider_unavailable",
                "reconcile" if started else "transient",
            )
        except ProviderError as error:
            disposition = error.disposition
            if job.started_at is not None and disposition == "transient":
                disposition = "reconcile"
            elif job.started_at is not None:
                disposition = "unknown"
            elif disposition == "unknown":
                disposition = "reconcile"
            if error.code not in PROVIDER_CODES or disposition not in {
                "permanent",
                "transient",
                "reconcile",
                "unknown",
            }:
                return self._failure(
                    job,
                    result,
                    "invalid_provider_receipt",
                    "unknown" if started else "permanent",
                )
            return self._failure(job, result, error.code, disposition)
        except (ValueError, TypeError, KeyError, ZoneInfoNotFoundError):
            return self._failure(
                job,
                result,
                "invalid_action_data",
                "unknown" if started else "permanent",
            )

    def _failure(self, job, result: dict, code: str, disposition: str) -> dict:
        try:
            status = fail(self.engine, job, code, disposition, self.clock())
        except LostLease:
            status = "LEASE_LOST"
        return {**result, "status": status, "reason": code}

    def _lookup(self, job) -> Receipt | None:
        if job.kind == "CANCEL_BOOKING":
            return self.calendar.lookup(
                job.action_key, cancellation_of=self._meeting(job).provider_reference
            )
        if job.kind == "BOOK":
            return self.calendar.lookup(job.action_key)
        return self.messenger.lookup(job.action_key)

    def _meeting(self, job):
        with self.engine.connect() as connection:
            row = connection.execute(
                text("""
                SELECT starts_at, timezone, state, provider_reference, join_url FROM meetings
                WHERE id = :id AND lead_id = :lead
            """),
                {"id": job.parameters["meeting_id"], "lead": job.lead_id},
            ).one_or_none()
        if row is None or row.state != "CONFIRMED" or not row.provider_reference:
            raise ProviderError("meeting_unconfirmed", "permanent")
        return row

    def _prepare(self, job):
        zone = job.parameters.get("zone", DEFAULT_ZONE)
        timezone = ZoneInfo(zone)
        locale = job.parameters.get("locale", "en")
        locale = locale if locale in OFFER else "en"
        if job.kind == "BOOK":
            slot = parse_slot(job.parameters["slot"])
            if slot.starts_at <= self.clock() or not self.calendar.is_available(
                slot, self.clock()
            ):
                raise ProviderError("slot_unavailable", "permanent")
            return BookingRequest(slot, job.action_key), None
        if job.kind == "CANCEL_BOOKING":
            return self._meeting(job).provider_reference, None
        offer = None
        if job.kind == "OFFER":
            now = self.clock()
            slots = tuple(
                slot
                for slot in sorted(
                    self.calendar.availability(now, zone), key=lambda s: s.starts_at
                )
                if slot.starts_at > now and slot.expires_at > now
            )[:2]
            if not slots:
                raise ProviderError("calendar_unavailable", "permanent")
            offer = (
                [slot_record(parse_slot(slot_record(slot))) for slot in slots],
                zone,
            )
            labels = "; ".join(
                f"{index}. {slot.starts_at.astimezone(timezone):%Y-%m-%d %H:%M}"
                for index, slot in enumerate(slots, 1)
            )
            body = OFFER[locale].format(zone=zone, slots=labels)
        elif job.kind == "CONFIRM":
            meeting = self._meeting(job)
            starts = meeting.starts_at.astimezone(ZoneInfo(meeting.timezone))
            body = CONFIRM[locale].format(
                mode="simulated "
                if meeting.provider_reference.startswith("simulated-")
                else "",
                slot=f"{starts:%Y-%m-%d %H:%M}",
                zone=meeting.timezone,
            )
            link = safe_join_url(meeting.join_url)
            if link:
                body = f"{body} {link}"
        elif job.kind == "FOLLOW_UP":
            body = FOLLOW_UP[locale]
        elif job.kind == "CLARIFY":
            fields = job.parameters["questions"]
            if len(fields) != job.parameters["question_count"] or len(
                set(fields)
            ) != len(fields):
                raise ValueError("invalid_questions")
            body = " ".join(QUESTIONS[locale][field] for field in fields)
        else:
            raise ValueError("invalid_action")
        return MessageRequest(job.destination_ref, body, job.action_key), offer
