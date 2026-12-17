from enum import StrEnum
from typing import Literal


class ConversationState(StrEnum):
    NEW = "NEW"
    QUALIFYING = "QUALIFYING"
    AWAITING_REPLY = "AWAITING_REPLY"
    SCORED = "SCORED"
    BOOKING = "BOOKING"
    BOOKED = "BOOKED"
    FOLLOW_UP_SENT = "FOLLOW_UP_SENT"
    PARKED = "PARKED"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    CLOSED = "CLOSED"


class TransitionRejected(ValueError):
    pass


S = ConversationState
AUTOMATED = {
    S.NEW: {S.QUALIFYING, S.HUMAN_REVIEW},
    S.QUALIFYING: {S.SCORED, S.HUMAN_REVIEW},
    S.AWAITING_REPLY: {S.QUALIFYING, S.HUMAN_REVIEW},
    S.SCORED: {S.QUALIFYING, S.AWAITING_REPLY, S.BOOKING, S.PARKED, S.HUMAN_REVIEW},
    S.BOOKING: {S.QUALIFYING, S.HUMAN_REVIEW},
    S.BOOKED: {S.HUMAN_REVIEW},
    S.FOLLOW_UP_SENT: {S.QUALIFYING, S.HUMAN_REVIEW},
    S.PARKED: {S.QUALIFYING, S.HUMAN_REVIEW},
    S.HUMAN_REVIEW: set(),
    S.CLOSED: set(),
}
CONFIRMATIONS = {
    (S.BOOKING, S.BOOKED),
    (S.SCORED, S.FOLLOW_UP_SENT),
    (S.BOOKED, S.PARKED),
    (S.BOOKED, S.BOOKING),
}


def transition(
    current: ConversationState,
    target: ConversationState,
    *,
    source: Literal["automation", "confirmation", "reviewer"] = "automation",
) -> ConversationState:
    if current == target:
        return current
    if source == "automation" and target in AUTOMATED[current]:
        return target
    if source == "confirmation" and (current, target) in CONFIRMATIONS:
        return target
    if (
        source == "reviewer"
        and current != S.CLOSED
        and (
            target in {S.HUMAN_REVIEW, S.CLOSED}
            or (current == S.HUMAN_REVIEW and target == S.SCORED)
        )
    ):
        return target
    raise TransitionRejected(f"{source} cannot move {current.value} to {target.value}")


def assessment_path(
    current: ConversationState, target: ConversationState
) -> tuple[ConversationState, ...]:
    if current in {S.HUMAN_REVIEW, S.CLOSED} or (
        current == target and current in {S.BOOKED, S.BOOKING}
    ):
        return (current,)
    if target == S.HUMAN_REVIEW:
        return (current, transition(current, target))
    if current == S.BOOKED:
        return (current,)
    path = [current]
    for step in (S.QUALIFYING, S.SCORED, target):
        if step != path[-1]:
            path.append(transition(path[-1], step))
    return tuple(path)
