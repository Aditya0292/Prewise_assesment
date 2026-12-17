import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.action_policy import Action, TrustedState, evaluate_action
from app.decisions.routing import Route
from app.decisions.states import ConversationState as State
from app.runtime import new_id


@dataclass(frozen=True)
class Appointment:
    meeting_id: UUID
    offer_id: UUID | None = None
    slot: dict | None = None
    zone: str | None = None
    reschedule: bool = False


SELECTION = re.compile(
    r"^(?:the |i (?:choose|pick|prefer) (?:the )?)?(first|second|1|2)"
    r"(?: (?:offered )?(?:slot|option))?(?: (?:please|works(?: for me)?|is fine))?[.! ]*$"
)
CANCEL = re.compile(
    r"^(?:please )?(cancel|reschedule) (?:my |the )?(?:meeting|booking|appointment)[.! ]*$"
)


def appointment_route(
    connection: Connection,
    lead_id: UUID,
    event_id: UUID | None,
    route: Route,
    trusted: TrustedState,
) -> Route:
    if event_id is None or route.reason not in {
        "booking_in_progress",
        "meeting_already_booked",
    }:
        return route
    body = connection.scalar(
        text("SELECT body FROM messages WHERE inbound_event_id = :event"),
        {"event": event_id},
    )
    if not body:
        return route
    message = " ".join(body.casefold().split())
    if route.reason == "booking_in_progress" and (
        match := SELECTION.fullmatch(message)
    ):
        offer = connection.execute(
            text("""
            SELECT action.id, offer.slots, offer.zone
            FROM booking_offers offer JOIN outbox_actions action ON action.id = offer.action_id
            WHERE action.lead_id = :lead AND action.state = 'SUCCEEDED'
            ORDER BY action.updated_at DESC, action.id DESC LIMIT 1
        """),
            {"lead": lead_id},
        ).one_or_none()
        if offer is None or connection.scalar(
            text("SELECT id FROM meetings WHERE offer_action_id = :offer"),
            {"offer": offer.id},
        ):
            return route
        index = 0 if match[1] in {"first", "1"} else 1
        if index >= len(offer.slots):
            return route
        if evaluate_action(trusted, Action("BOOK")).allowed:
            return Route(
                "BOOK",
                State.BOOKING,
                "slot_selected",
                appointment=Appointment(
                    new_id(), offer.id, offer.slots[index], offer.zone
                ),
            )
    if route.reason == "meeting_already_booked" and (
        match := CANCEL.fullmatch(message)
    ):
        meeting = connection.execute(
            text("""
            SELECT id, timezone FROM meetings WHERE lead_id = :lead AND state = 'CONFIRMED'
            ORDER BY created_at DESC, id DESC LIMIT 1
        """),
            {"lead": lead_id},
        ).one_or_none()
        if meeting and evaluate_action(trusted, Action("CANCEL_BOOKING")).allowed:
            return Route(
                "CANCEL_BOOKING",
                State.BOOKED,
                "meeting_change_requested",
                appointment=Appointment(
                    meeting.id,
                    zone=meeting.timezone,
                    reschedule=match[1] == "reschedule",
                ),
            )
    return route


def save_selection(
    connection: Connection, lead_id: UUID, plan: Appointment, now: datetime
) -> None:
    connection.execute(
        text("""
        INSERT INTO meetings (id, lead_id, offer_action_id, slot_ref, timezone, starts_at, created_at)
        VALUES (:id, :lead, :offer, :slot, :zone, :starts, :now)
    """),
        {
            "id": plan.meeting_id,
            "lead": lead_id,
            "offer": plan.offer_id,
            "slot": plan.slot["id"],
            "zone": plan.zone,
            "starts": datetime.fromisoformat(plan.slot["starts_at"]),
            "now": now,
        },
    )
