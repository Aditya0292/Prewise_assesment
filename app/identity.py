from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.consent import cancel_pending_effects, record_review
from app.decisions.states import ConversationState, transition

SIMULATOR_SCOPE = "local"
SIMULATED_IDENTITIES = {
    ("website", "visitor-42"): ("fixture:synthetic-42",),
    ("instagram", "ig-user-42"): ("fixture:synthetic-42",),
}


@dataclass(frozen=True)
class LinkedIdentity:
    identity_id: UUID
    lead_id: UUID


def resolve_identity(
    connection: Connection,
    source: str,
    channel_id: str,
    verified_keys: tuple[str, ...],
    now: datetime,
    new_id: Callable[[], UUID],
) -> LinkedIdentity | None:
    keys = sorted(set(verified_keys))
    lock_names = [f"channel:{source}:{SIMULATOR_SCOPE}:{channel_id}"]
    lock_names.extend(f"verified:{key}" for key in keys)
    locks = {
        int.from_bytes(sha256(name.encode()).digest()[:8], "big", signed=True)
        for name in lock_names
    }
    for lock in sorted(locks):
        connection.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": lock})

    channel = {"source": source, "scope": SIMULATOR_SCOPE, "channel_id": channel_id}
    existing = connection.execute(
        text("""
            SELECT id, lead_id FROM identities
            WHERE source = :source AND channel_scope = :scope AND channel_identity = :channel_id
        """),
        channel,
    ).one_or_none()
    verified = connection.execute(
        text("""
            SELECT lead_id FROM verified_identity_links WHERE verification_key = ANY(:keys)
            UNION
            SELECT lead_id FROM identities
            WHERE verified_identity_key = ANY(:keys) AND lead_id IS NOT NULL
        """),
        {"keys": keys},
    )
    candidates = set(verified.scalars())
    if existing is not None and existing.lead_id is not None:
        candidates.add(existing.lead_id)
    if len(candidates) > 1:
        place_identity_holds(connection, sorted(candidates), now, new_id)
        return None

    lead_id = next(iter(candidates), None)
    if lead_id is None:
        lead_id = new_id()
        connection.execute(
            text("""
                INSERT INTO leads (id, original_source, created_at, updated_at)
                VALUES (:id, :source, :now, :now)
            """),
            {"id": lead_id, "source": source, "now": now},
        )

    channel_data = {
        **channel,
        "lead_id": lead_id,
        "key": keys[0] if keys else None,
        "provenance": "simulator_registry" if keys else None,
        "now": now,
    }
    if existing is None:
        identity_id = new_id()
        connection.execute(
            text("""
                INSERT INTO identities
                    (id, lead_id, source, channel_scope, channel_identity,
                     verified_identity_key, verification_provenance, created_at)
                VALUES (:id, :lead_id, :source, :scope, :channel_id, :key, :provenance, :now)
            """),
            {**channel_data, "id": identity_id},
        )
    else:
        identity_id = existing.id
        if existing.lead_id is None or keys:
            connection.execute(
                text("""
                    UPDATE identities
                    SET lead_id = :lead_id,
                        verified_identity_key = COALESCE(verified_identity_key, :key),
                        verification_provenance = COALESCE(verification_provenance, :provenance)
                    WHERE id = :id
                """),
                {**channel_data, "id": identity_id},
            )
    if keys:
        connection.execute(
            text("""
                INSERT INTO verified_identity_links (verification_key, lead_id, created_at)
                VALUES (:key, :lead_id, :now)
                ON CONFLICT (verification_key) DO NOTHING
            """),
            [{"key": key, "lead_id": lead_id, "now": now} for key in keys],
        )
    return LinkedIdentity(identity_id=identity_id, lead_id=lead_id)


def place_identity_holds(
    connection: Connection,
    lead_ids: list[UUID],
    now: datetime,
    new_id: Callable[[], UUID],
) -> None:
    for lead_id in lead_ids:
        lead = connection.execute(
            text(
                "SELECT state, identity_hold FROM leads WHERE id = :lead_id FOR UPDATE"
            ),
            {"lead_id": lead_id},
        ).one()
        current = ConversationState(lead.state)
        target = (
            current
            if current == ConversationState.CLOSED
            else transition(current, ConversationState.HUMAN_REVIEW)
        )
        connection.execute(
            text("""
                UPDATE leads SET identity_hold = TRUE, state = :state,
                    conversation_version = conversation_version + :increment, updated_at = :now
                WHERE id = :lead_id
            """),
            {
                "lead_id": lead_id,
                "now": now,
                "state": target.value,
                "increment": int(not lead.identity_hold or target != current),
            },
        )
        cancel_pending_effects(connection, lead_id, now)
        record_review(connection, lead_id, ("identity_conflict",), now, new_id)
