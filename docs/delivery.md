# Delivery and booking

The offline worker polls due outbox rows with expiring leases. It checks the current lead version, recipient, consent, ownership, review state and pause switch before reserving quota and recording a dispatch start. The provider call runs outside that transaction. A later acknowledgement requires the same lease token. An accepted provider effect may still complete between the last policy check and a new opt-out. In that case reconciliation records the provider receipt, and the current lead state prevents further automated contact.

## Local workflow

Run these commands from the repository root after submitting a synthetic inbound event and applying migrations.

```text
uv run --locked python -m app.converse run-one
uv run --locked python -m app.dispatch drain
```

The dispatch command uses a PostgreSQL-backed calendar and messenger simulator. Their receipts commit independently of the outbox acknowledgement, so they survive a process restart. A Hot lead receives a stored offer for validated 30-minute slots in Asia/Kolkata. A linked sender can reply with “First slot please” or “Second slot please.” Process the reply with the same two commands to recheck availability, create one booking and send a separate confirmation. The simulator labels confirmations and supplies no meeting link.

The worker uses approved locale-specific templates and formats dates from IANA time zones. It ignores arbitrary text in action parameters. A stale or occupied slot can trigger a fresh offer, while unavailable calendars and terminal provider failures create review tasks. “Cancel my meeting” and “Reschedule my meeting” cancel the verified booking. Rescheduling offers alternatives after the calendar confirms cancellation.

Queued clarification intents have a provisional deadline. Confirmed delivery starts the full configured no-reply window. A reply can cancel waiting work. The dispatch reservation records the question count before sending.

## Retries and recovery

- A definite transient rejection backs off by five seconds, then 15 seconds, with at most three attempts before review.
- After a crash or a timeout with an uncertain outcome, the worker queries the provider by stable action key. It records an existing receipt without repeating the call. A transient lookup failure can retry within the budget. If the provider supplies no receipt, the action becomes unresolved and goes to review.
- Use `python -m app.dispatch replay ACTION_UUID` for a current action whose recorded terminal failure was a definite rate limit or temporary outage. It keeps the action key, retains failure history and makes the next worker recheck policy. An unresolved, stale or suppressed action cannot be replayed through this command.
- The application claims a calendar slot in PostgreSQL before booking, so its own workers cannot book the same start time simultaneously. A separate calendar user can change availability between the provider check and event creation.

## Google Calendar adapter

`app.effects.google_calendar.GoogleCalendar` accepts a dedicated test calendar ID and an OAuth access token supplied by the caller. It implements FreeBusy, event creation with a stable event ID, receipt lookup and cancellation. It requests Meet conference data and displays a verified Meet URL if Google returns one. The adapter sends no attendee list. Standard CLI delivery stays on the simulator. For an authorized calendar test, explicitly instantiate this adapter as the calendar argument to `DeliveryWorker` and keep `SimulatedProvider` as the messenger. Use an OAuth token with access to that calendar and the appropriate FreeBusy and event permissions. The HTTP adapter was tested with mocked responses. [FreeBusy](https://developers.google.com/workspace/calendar/api/v3/reference/freebusy/query) · [Event creation](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert) · [Event cancellation](https://developers.google.com/workspace/calendar/api/v3/reference/events/delete)

## Independent scenarios

```text
uv run --locked python -m app.scenarios --input leadpilot-kit/checks/events.jsonl --output artifacts/observed.jsonl
uv run --locked python leadpilot-kit/checks/verify.py artifacts/observed.jsonl
```

The runner requires the disposable PostgreSQL URL. Each case starts in its own schema. The application reads only the scenario steps. The separate checker reads the expected outcomes. The runner's attempt counts come from the dispatch journal, while the observations count confirmed receipts and meetings.
