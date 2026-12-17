import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from decimal import Decimal
from time import monotonic, sleep
from typing import Literal

from app.qualification.context import QualificationContext
from app.qualification.evidence import InvalidEvidence, validate_response
from app.qualification.prompt_pack import Variant, checksum, system_prompt
from app.qualification.provider import PROVIDER_CODES, ProviderFailure, safe_model_name
from app.qualification.schema import BUSINESS_FIELDS, SCHEMA_VERSION, Qualification
from app.runtime import (
    ExtractionRequest,
    FakeProviderError,
    ModelPort,
    ModelResponse,
    TokenUsage,
)

MAX_ATTEMPTS = 3
MAX_OUTPUT_CHARS = 12_000
DEADLINE_SECONDS = 15.0
ATTEMPT_SECONDS = 7.0


@dataclass(frozen=True)
class Attempt:
    number: int
    repair: bool
    status: str
    elapsed_ms: int
    model: str | None
    usage: TokenUsage | None
    system_checksum: str


@dataclass(frozen=True)
class Outcome:
    status: Literal["VALIDATED", "FALLBACK"]
    facts: Qualification | None
    error: str | None
    variant: Variant
    mode: str
    attempts: tuple[Attempt, ...]
    elapsed_ms: int
    estimated_usd: Decimal | None

    def safe_trace(self) -> dict:
        return {
            "status": self.status,
            "error": self.error,
            "variant": self.variant,
            "prompt_version": f"{self.variant}-v1",
            "schema_version": SCHEMA_VERSION,
            "mode": self.mode,
            "elapsed_ms": self.elapsed_ms,
            "provisional": self.facts is None,
            "confidence": 0 if self.facts is None else None,
            "attempts": [asdict(attempt) for attempt in self.attempts],
            "estimated_usd": str(self.estimated_usd)
            if self.estimated_usd is not None
            else None,
            "validated_fields": [
                field
                for field in BUSINESS_FIELDS
                if self.facts is not None and getattr(self.facts, field) is not None
            ],
            "review_required": self.facts is None
            or bool(self.facts.conflicts or self.facts.risk_flags),
        }


def redacted_rejection(raw: str) -> dict:
    """Describe only allowlisted field shapes. Never echo rejected values or text."""
    if len(raw) <= MAX_OUTPUT_CHARS:
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            data = None
        if isinstance(data, dict):
            safe_keys = (
                *BUSINESS_FIELDS,
                "language",
                "risk_flags",
                "missing_fields",
                "conflicts",
            )
            return {key: type(data[key]).__name__ for key in safe_keys if key in data}
    return {"body": "omitted"}


class Qualifier:
    def __init__(
        self,
        provider: ModelPort,
        *,
        timer: Callable[[], float] = monotonic,
        wait: Callable[[float], None] = sleep,
        deadline_seconds: float = DEADLINE_SECONDS,
        usd_per_million: tuple[Decimal, Decimal] | None = None,
    ) -> None:
        if not 0 < deadline_seconds <= DEADLINE_SECONDS:
            raise ValueError(
                f"Qualification deadline must be within {DEADLINE_SECONDS:g} seconds"
            )
        self.provider = provider
        self.mode = getattr(provider, "mode", "offline")
        self.timer = timer
        self.wait = wait
        self.deadline_seconds = deadline_seconds
        self.usd_per_million = usd_per_million

    def qualify(
        self,
        context: QualificationContext,
        variant: Variant = "B",
        *,
        before_attempt: Callable[[int, bool, str], None] | None = None,
        after_attempt: Callable[[Attempt], None] | None = None,
    ) -> Outcome:
        baseline = system_prompt(variant)
        started = self.timer()
        deadline = started + self.deadline_seconds
        traces = []
        error = "no_context"
        facts = None
        repair = False
        repair_input = {}
        for number in range(1, MAX_ATTEMPTS + 1) if context.turns else ():
            if self.timer() >= deadline:
                error = "deadline_exceeded"
                break
            system = system_prompt(variant, repair=True) if repair else baseline
            system_hash = checksum(system)
            if before_attempt is not None:
                before_attempt(number, repair, system_hash)
            attempt_started = self.timer()
            remaining = deadline - attempt_started
            if remaining <= 0:
                error = "deadline_exceeded"
                break
            request = ExtractionRequest(
                turns=context.turns,
                prompt_version=f"{variant}-v1",
                system=system,
                data_json=json.dumps(
                    {**context.data(), **repair_input}, ensure_ascii=False
                ),
                timeout_seconds=min(remaining, ATTEMPT_SECONDS),
                repair=repair,
            )
            outcome, retry, model, usage, raw, details = (
                "validated",
                False,
                None,
                None,
                "",
                (),
            )
            try:
                response = self.provider.extract(request)
                if isinstance(response, ModelResponse):
                    model, usage, raw = (
                        safe_model_name(response.model),
                        response.usage,
                        response.text,
                    )
                else:
                    model, raw = "scripted-offline", response
                if len(raw) > MAX_OUTPUT_CHARS:
                    raise InvalidEvidence("output_too_large")
                facts = validate_response(raw, context)
            except InvalidEvidence as problem:
                outcome, details = problem.code, problem.details
            except ProviderFailure as failure:
                known = failure.code in PROVIDER_CODES
                outcome = failure.code if known else "provider_response_invalid"
                retry = known and failure.retryable
                model, usage = safe_model_name(failure.model), failure.usage
            except (FakeProviderError, TimeoutError) as failure:
                outcome = (
                    "provider_timeout"
                    if isinstance(failure, TimeoutError)
                    else "provider_unavailable"
                )
                retry = True
            if self.timer() >= deadline:
                facts, outcome, retry = None, "deadline_exceeded", False
            trace = Attempt(
                number,
                repair,
                outcome,
                self._elapsed(attempt_started),
                model,
                usage,
                system_hash,
            )
            traces.append(trace)
            if after_attempt is not None:
                after_attempt(trace)
            if facts is not None:
                error = None
                break
            error = outcome
            if repair or number == MAX_ATTEMPTS:
                break
            if outcome in {
                "invalid_json",
                "invalid_schema",
                "citation_mismatch",
                "conflict_mismatch",
                "unsupported_evidence",
                "output_too_large",
            }:
                repair = True
                repair_input = {
                    "validation_codes": [outcome, *details],
                    "rejected_output": redacted_rejection(raw),
                }
            elif retry:
                self.wait(min(0.1 * 2 ** (number - 1), max(0, deadline - self.timer())))
            else:
                break
        return Outcome(
            "VALIDATED" if facts else "FALLBACK",
            facts,
            error,
            variant,
            self.mode,
            tuple(traces),
            self._elapsed(started),
            self._cost(traces),
        )

    def _elapsed(self, started: float) -> int:
        return max(0, round((self.timer() - started) * 1000))

    def _cost(self, traces: list[Attempt]) -> Decimal | None:
        if (
            self.usd_per_million is None
            or not traces
            or any(attempt.usage is None for attempt in traces)
        ):
            return None
        input_rate, output_rate = self.usd_per_million
        return sum(
            (
                attempt.usage.input_tokens * input_rate
                + attempt.usage.output_tokens * output_rate
            )
            / Decimal(1_000_000)
            for attempt in traces
        )
