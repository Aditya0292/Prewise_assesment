from datetime import datetime
from hashlib import sha256
from urllib.parse import quote

import httpx
from pydantic import SecretStr

from app.effects.providers import SLOT_LENGTH, ProviderError, Receipt, candidate_slots
from app.runtime import BookingRequest, Slot

BASE = "https://www.googleapis.com/calendar/v3"


class GoogleCalendar:
    """Explicitly configured calendar adapter for an authorized test calendar."""

    def __init__(self, calendar_id: str, token: SecretStr, *, transport=None):
        if not calendar_id.strip() or not token.get_secret_value().strip():
            raise ValueError(
                "Set a calendar ID and an OAuth access token for the test calendar"
            )
        self._id = calendar_id
        self._token = token
        self._transport = transport
        self._events = f"/calendars/{quote(calendar_id, safe='')}/events"

    def _request(
        self, method: str, path: str, *, mutating=False, **kwargs
    ) -> httpx.Response:
        try:
            with httpx.Client(
                transport=self._transport, timeout=4, trust_env=False
            ) as client:
                response = client.request(
                    method,
                    BASE + path,
                    headers={
                        "Authorization": f"Bearer {self._token.get_secret_value()}"
                    },
                    **kwargs,
                )
        except httpx.TransportError:
            raise ProviderError(
                "provider_unavailable", "unknown" if mutating else "transient"
            ) from None
        if response.status_code == 429:
            raise ProviderError("rate_limited", "transient")
        if response.status_code >= 500 or response.status_code == 408:
            raise ProviderError(
                "provider_unavailable", "unknown" if mutating else "transient"
            )
        return response

    def _free(self, slots: tuple[Slot, ...], zone: str) -> tuple[Slot, ...]:
        response = self._request(
            "POST",
            "/freeBusy",
            json={
                "timeMin": slots[0].starts_at.isoformat(),
                "timeMax": (slots[-1].starts_at + SLOT_LENGTH).isoformat(),
                "timeZone": zone,
                "items": [{"id": self._id}],
            },
        )
        if response.status_code != 200:
            raise ProviderError("calendar_rejected", "permanent")
        try:
            calendar = response.json()["calendars"][self._id]
            if calendar.get("errors"):
                raise ValueError()
            busy = [
                (
                    datetime.fromisoformat(item["start"]),
                    datetime.fromisoformat(item["end"]),
                )
                for item in calendar["busy"]
            ]
            return tuple(
                slot
                for slot in slots
                if not any(
                    start < slot.starts_at + SLOT_LENGTH and end > slot.starts_at
                    for start, end in busy
                )
            )
        except (ValueError, KeyError, TypeError):
            raise ProviderError("calendar_unavailable", "permanent") from None

    def availability(self, after: datetime, zone: str) -> tuple[Slot, ...]:
        return self._free(candidate_slots(after, zone), zone)

    def is_available(self, slot: Slot, now: datetime) -> bool:
        return now < slot.expires_at and bool(self._free((slot,), "UTC"))

    @staticmethod
    def _event_id(key: str) -> str:
        return sha256(key.encode()).hexdigest()

    def _receipt(self, response: httpx.Response, expected: str) -> Receipt:
        try:
            event = response.json()
            if (
                event["id"] != expected
                or event.get("status") != "confirmed"
                or event["extendedProperties"]["private"]["leadpilotId"] != expected
            ):
                raise ValueError()
            return Receipt(event["id"], event.get("hangoutLink"))
        except (ValueError, KeyError, TypeError):
            raise ProviderError("invalid_provider_receipt", "unknown") from None

    def book(self, request: BookingRequest) -> Receipt:
        event_id = self._event_id(request.action_key)
        slot = request.slot
        response = self._request(
            "POST",
            self._events,
            mutating=True,
            params={"sendUpdates": "none", "conferenceDataVersion": 1},
            json={
                "id": event_id,
                "summary": "NextGen Lead consultation",
                "start": {"dateTime": slot.starts_at.isoformat()},
                "end": {"dateTime": (slot.starts_at + SLOT_LENGTH).isoformat()},
                "extendedProperties": {"private": {"leadpilotId": event_id}},
                "conferenceData": {
                    "createRequest": {
                        "requestId": event_id,
                        "conferenceSolutionKey": {"type": "hangoutsMeet"},
                    }
                },
            },
        )
        if response.status_code == 409:
            receipt = self.lookup(request.action_key)
            if receipt:
                return receipt
            raise ProviderError("effect_outcome_unknown", "unknown")
        if response.status_code != 200 and response.status_code != 201:
            raise ProviderError("calendar_rejected", "permanent")
        return self._receipt(response, event_id)

    def cancel(self, reference: str, key: str) -> Receipt:
        response = self._request(
            "DELETE",
            f"{self._events}/{quote(reference, safe='')}",
            mutating=True,
            params={"sendUpdates": "none"},
        )
        if response.status_code in (204, 410):
            return Receipt(self._event_id(key))
        if response.status_code == 404:
            raise ProviderError("effect_outcome_unknown", "unknown")
        raise ProviderError("calendar_rejected", "permanent")

    def lookup(self, key: str, *, cancellation_of: str | None = None) -> Receipt | None:
        event_id = self._event_id(key)
        response = self._request(
            "GET", f"{self._events}/{quote(cancellation_of or event_id, safe='')}"
        )
        if cancellation_of:
            if response.status_code == 410 or (
                response.status_code == 200
                and response.json().get("status") == "cancelled"
            ):
                return Receipt(event_id)
            return None
        return (
            self._receipt(response, event_id) if response.status_code == 200 else None
        )
