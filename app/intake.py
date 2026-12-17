import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from time import perf_counter
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.consent import apply_intake_safety
from app.decisions.timers import cancel_waiting_clarification
from app.identity import resolve_identity
from app.runtime import new_id, utc_now
from app.safety import detect_safety
from app.telemetry import emit

Source = Literal["website", "instagram"]


@dataclass(frozen=True)
class InboundEvent:
    source: Source
    provider_event_id: str
    channel_identity: str
    message: str
    claimed_contacts: dict[str, str]
    display_name: str | None
    reply_reference: str | None
    fingerprint: str
    verified_keys: tuple[str, ...]


@dataclass(frozen=True)
class Receipt:
    id: UUID
    status: Literal["accepted", "duplicate", "conflict"]


class Intake:
    def __init__(
        self,
        engine: Engine,
        clock: Callable[[], datetime] = utc_now,
        id_factory: Callable[[], UUID] = new_id,
    ) -> None:
        self.engine = engine
        self.clock = clock
        self.new_id = id_factory

    def accept(self, event: InboundEvent) -> Receipt:
        start = perf_counter()
        receipt = self._accept(event)
        emit(
            "input_gate",
            receipt.id,
            source=event.source,
            status=receipt.status,
            duration_ms=(perf_counter() - start) * 1000,
            mode="offline",
        )
        return receipt

    def _accept(self, event: InboundEvent) -> Receipt:
        now = self.clock()
        event_id = self.new_id()
        event_key = {
            "source": event.source,
            "provider_event_id": event.provider_event_id,
        }
        with self.engine.begin() as connection:
            inserted = connection.execute(
                text("""
                    INSERT INTO inbound_events
                        (id, source, provider_event_id, payload_digest, channel_identity,
                         restricted_payload, reply_reference, received_at)
                    VALUES (:id, :source, :provider_event_id, :digest, :channel_identity,
                            CAST(:payload AS jsonb), :reply_reference, :now)
                    ON CONFLICT (source, provider_event_id) DO NOTHING
                    RETURNING id
                """),
                {
                    **event_key,
                    "id": event_id,
                    "digest": event.fingerprint,
                    "channel_identity": event.channel_identity,
                    "payload": json.dumps(
                        {
                            "message": event.message,
                            "claimed_contacts": event.claimed_contacts,
                            "display_name": event.display_name,
                            "reply_reference": event.reply_reference,
                            "verified_identity_keys": event.verified_keys,
                        }
                    ),
                    "reply_reference": event.reply_reference,
                    "now": now,
                },
            ).scalar_one_or_none()
            if inserted is None:
                existing = connection.execute(
                    text("""
                        SELECT id, payload_digest FROM inbound_events
                        WHERE source = :source AND provider_event_id = :provider_event_id
                    """),
                    event_key,
                ).one()
                if existing.payload_digest == event.fingerprint:
                    return Receipt(existing.id, "duplicate")
                connection.execute(
                    text("""
                        INSERT INTO error_queue (id, event_id, error_code, created_at)
                        VALUES (:id, :event_id, 'EVENT_PAYLOAD_CONFLICT', :now)
                        ON CONFLICT (event_id) WHERE error_code = 'EVENT_PAYLOAD_CONFLICT'
                        DO NOTHING
                    """),
                    {"id": self.new_id(), "event_id": existing.id, "now": now},
                )
                return Receipt(existing.id, "conflict")

            resolution = resolve_identity(
                connection,
                event.source,
                event.channel_identity,
                event.verified_keys,
                now,
                self.new_id,
            )
            if resolution is None:
                connection.execute(
                    text("""
                        INSERT INTO error_queue (id, event_id, error_code, created_at)
                        VALUES (:id, :event_id, 'IDENTITY_CONFLICT', :now)
                    """),
                    {"id": self.new_id(), "event_id": event_id, "now": now},
                )
            else:
                self._save_turn(
                    connection,
                    event,
                    event_id,
                    resolution.identity_id,
                    resolution.lead_id,
                    now,
                )
            return Receipt(event_id, "accepted")

    def _save_turn(
        self,
        connection: Connection,
        event: InboundEvent,
        event_id: UUID,
        identity_id: UUID,
        lead_id: UUID,
        now: datetime,
    ) -> None:
        connection.execute(
            text(
                "UPDATE inbound_events SET identity_id = :identity_id WHERE id = :event_id"
            ),
            {"identity_id": identity_id, "event_id": event_id},
        )
        updated = connection.execute(
            text("""
                UPDATE leads
                SET conversation_version = conversation_version + 1, updated_at = :now
                WHERE id = :lead_id RETURNING conversation_version, identity_hold
            """),
            {"lead_id": lead_id, "now": now},
        ).one()
        cancel_waiting_clarification(connection, lead_id, now)
        turn = {
            "lead_id": lead_id,
            "event_id": event_id,
            "source": event.source,
            "body": event.message,
            "version": updated.conversation_version,
            "now": now,
        }
        connection.execute(
            text("""
                INSERT INTO messages (id, lead_id, inbound_event_id, source, role, body,
                                      conversation_version, created_at)
                VALUES (:id, :lead_id, :event_id, :source, 'customer', :body, :version, :now)
            """),
            {**turn, "id": self.new_id()},
        )
        connection.execute(
            text("""
                INSERT INTO activity_history (id, lead_id, kind, details, created_at)
                VALUES (:id, :lead_id, 'INBOUND_ACCEPTED',
                        jsonb_build_object('event_id', CAST(:event_id AS text),
                                           'source', CAST(:source AS text)), :now)
            """),
            {**turn, "id": self.new_id()},
        )
        apply_intake_safety(
            connection,
            lead_id,
            event_id,
            detect_safety(event.message),
            now,
            self.new_id,
        )
        if not updated.identity_hold:
            connection.execute(
                text("""
                    INSERT INTO outbox_actions (id, lead_id, inbound_event_id, conversation_version,
                                                action_key, kind, scheduled_at, created_at, updated_at)
                    VALUES (:id, :lead_id, :event_id, :version, :key, 'PROCESS_INBOUND',
                            :now, :now, :now)
                """),
                {**turn, "id": self.new_id(), "key": f"inbound:{event_id}"},
            )
