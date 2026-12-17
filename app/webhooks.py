import json
import re
from collections.abc import Mapping
from hashlib import sha256
from secrets import compare_digest
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    StringConstraints,
    ValidationError,
    field_validator,
)
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import ClientDisconnect

from app.intake import InboundEvent, Intake, Source
from app.intake_rate import take_intake_slot
from app.privacy import storage_unavailable
from app.runtime import new_id
from app.settings import LOCAL_HOSTS, Settings
from app.telemetry import emit

MAX_BODY_BYTES = 16_384
SIMULATOR_HEADER = "X-LeadPilot-Simulator-Token"
ProviderId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
Message = Annotated[str, StringConstraints(min_length=1, max_length=4_000)]
Name = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Email = Annotated[str, StringConstraints(min_length=1, max_length=254)]
Phone = Annotated[str, StringConstraints(min_length=1, max_length=32)]
Registry = Mapping[tuple[str, str], tuple[str, ...]]


class StrictPayload(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    @field_validator("*")
    @classmethod
    def validate_text(cls, value):
        if isinstance(value, str):
            if not value.strip() or "\x00" in value:
                raise ValueError("Invalid text")
            value.encode("utf-8")
        return value


class Contacts(StrictPayload):
    email: Email | None = None
    phone: Phone | None = None


class WebsitePayload(StrictPayload):
    submission_id: ProviderId
    visitor_id: ProviderId
    message: Message
    display_name: Name | None = None
    contact: Contacts | None = None
    reply_reference: ProviderId | None = None


class InstagramPayload(StrictPayload):
    message_id: ProviderId
    sender_id: ProviderId
    text: Message
    display_name: Name | None = None
    reply_reference: ProviderId | None = None


class RequestProblem(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code


def unique_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def reject_json_constant(value: str):
    raise ValueError(f"Non-standard JSON constant {value}")


async def read_json(request: Request):
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise RequestProblem(415, "json_required")
    if request.headers.get("content-encoding", "identity").lower() != "identity":
        raise RequestProblem(415, "unsupported_encoding")
    length = request.headers.get("content-length")
    if length is not None:
        if not re.fullmatch(r"[0-9]+", length):
            raise RequestProblem(400, "invalid_content_length")
        digits = length.lstrip("0")
        if len(digits) > 5 or int(digits or "0") > MAX_BODY_BYTES:
            raise RequestProblem(413, "body_too_large")

    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BODY_BYTES:
                raise RequestProblem(413, "body_too_large")
            body.extend(chunk)
        return json.loads(
            body.decode("utf-8"),
            object_pairs_hook=unique_json_keys,
            parse_constant=reject_json_constant,
        )
    except (ValueError, RecursionError, ClientDisconnect):
        raise RequestProblem(400, "malformed_json") from None


def normalize_email(email: str) -> str:
    local, sep, domain = email.strip().rpartition("@")
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    if (
        not sep
        or len(local) > 64
        or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+", local)
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or not re.fullmatch(rf"{label}(?:\.{label})+", domain)
    ):
        raise ValueError("Invalid email")
    return f"{local}@{domain.lower()}"


def normalize_phone(phone: str) -> str:
    if not re.fullmatch(r"\+?[0-9 ().-]+", phone.strip()):
        raise ValueError("Invalid phone")
    compact = re.sub(r"[ ().-]", "", phone.strip())
    if re.fullmatch(r"\+[1-9][0-9]{7,14}", compact):
        return compact
    if re.fullmatch(r"[6-9][0-9]{9}", compact):
        return f"+91{compact}"
    raise ValueError("An explicit country code is required for this phone number")


def normalize_event(source: Source, data, registry: Registry) -> InboundEvent:
    contacts = {}
    if source == "website":
        payload = WebsitePayload.model_validate(data)
        event_id, identity, message = (
            payload.submission_id,
            payload.visitor_id,
            payload.message,
        )
        if payload.contact is not None:
            if payload.contact.email is not None:
                contacts["email"] = normalize_email(payload.contact.email)
            if payload.contact.phone is not None:
                contacts["phone"] = normalize_phone(payload.contact.phone)
    else:
        payload = InstagramPayload.model_validate(data)
        event_id, identity, message = (
            payload.message_id,
            payload.sender_id,
            payload.text,
        )
    canonical = json.dumps(payload.model_dump(), sort_keys=True, separators=(",", ":"))
    return InboundEvent(
        source=source,
        provider_event_id=event_id,
        channel_identity=identity,
        message=message,
        claimed_contacts=contacts,
        display_name=payload.display_name,
        reply_reference=payload.reply_reference,
        fingerprint=sha256(canonical.encode("utf-8")).hexdigest(),
        verified_keys=registry.get((source, identity), ()),
    )


def webhook_router(settings: Settings, intake: Intake, registry: Registry) -> APIRouter:
    router = APIRouter(prefix="/webhooks")

    async def handle(request: Request, source: Source) -> JSONResponse:
        correlation_id = str(new_id())
        try:
            if request.client is None or request.client.host not in LOCAL_HOSTS:
                raise RequestProblem(403, "loopback_required")
            if any(
                header in request.headers
                for header in ("X-Hub-Signature", "X-Hub-Signature-256")
            ):
                raise RequestProblem(403, "live_ingress_disabled")
            supplied = request.headers.getlist(SIMULATOR_HEADER)
            token = settings.simulator_token
            if (
                token is None
                or not token.get_secret_value()
                or len(supplied) != 1
                or not compare_digest(
                    supplied[0].encode(), token.get_secret_value().encode()
                )
            ):
                raise RequestProblem(401, "simulator_unauthorized")
            retry_after = await run_in_threadpool(
                take_intake_slot,
                intake.engine,
                source,
                intake.clock(),
                settings.intake_rate_limit,
                settings.intake_rate_window_seconds,
            )
            if retry_after:
                emit(
                    "input_gate",
                    correlation_id,
                    source=source,
                    status="rejected",
                    error="rate_limited",
                )
                return JSONResponse(
                    status_code=429,
                    content={"error": "rate_limited", "correlation_id": correlation_id},
                    headers={"Retry-After": str(retry_after)},
                )
            data = await read_json(request)
            try:
                event = normalize_event(source, data, registry)
            except (ValidationError, ValueError):
                raise RequestProblem(422, "invalid_payload") from None
            receipt = await run_in_threadpool(intake.accept, event)
            if receipt.status == "conflict":
                raise RequestProblem(409, "event_payload_conflict")
        except SQLAlchemyError:
            emit(
                "input_gate",
                correlation_id,
                source=source,
                status="failed",
                error="storage_unavailable",
            )
            return storage_unavailable()
        except RequestProblem as problem:
            emit(
                "input_gate",
                correlation_id,
                source=source,
                status="rejected",
                error=problem.code,
            )
            return JSONResponse(
                status_code=problem.status,
                content={"error": problem.code, "correlation_id": correlation_id},
            )
        return JSONResponse(
            status_code=202 if receipt.status == "accepted" else 200,
            content={"receipt_id": str(receipt.id), "status": receipt.status},
        )

    @router.post("/website")
    async def website(request: Request) -> JSONResponse:
        return await handle(request, "website")

    @router.post("/instagram")
    async def instagram(request: Request) -> JSONResponse:
        return await handle(request, "instagram")

    return router
