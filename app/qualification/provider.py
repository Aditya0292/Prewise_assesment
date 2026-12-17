import asyncio
import json
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

import httpx
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.qualification.context import QualificationContext
from app.qualification.evidence import offline_proposal
from app.runtime import ExtractionRequest, ModelResponse, TokenUsage

OPENAI_ENDPOINT = "https://api.openai.com/v1/chat/completions"
MISTRAL_ENDPOINT = "https://api.mistral.ai/v1/chat/completions"
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
MAX_RESPONSE_BYTES = 96_000
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
PROVIDER_CODES = frozenset(
    {
        "provider_unavailable",
        "provider_timeout",
        "provider_auth",
        "provider_request_rejected",
        "provider_response_invalid",
        "provider_refusal",
    }
)


def safe_model_name(name: object) -> str | None:
    return name if isinstance(name, str) and MODEL_NAME.fullmatch(name) else None


class ProviderFailure(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        retryable: bool = False,
        usage: TokenUsage | None = None,
        model: str | None = None,
    ):
        self.code = code
        self.retryable = retryable
        self.usage = usage
        self.model = model
        super().__init__(code)


class BenchmarkSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LEADPILOT_LLM_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )
    provider: Literal["openai", "mistral", "openrouter"] = "openai"
    api_key: SecretStr | None = None
    model: str | None = None
    reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    input_usd_per_million: Annotated[Decimal, Field(ge=0)] | None = None
    output_usd_per_million: Annotated[Decimal, Field(ge=0)] | None = None


class OfflineModel:
    mode = "offline"

    def extract(self, request: ExtractionRequest) -> ModelResponse:
        data = json.loads(request.data_json)
        context = QualificationContext(
            request.turns, date.fromisoformat(data["reference_date"])
        )
        facts = offline_proposal(context)
        return ModelResponse(facts.model_dump_json(), "offline-rules-v1")


class OpenAIModel:
    mode = "benchmark"

    def __init__(
        self,
        configuration: BenchmarkSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        key = configuration.api_key
        if key is None or not key.get_secret_value().strip():
            raise ValueError("Set LEADPILOT_LLM_API_KEY for benchmark mode")
        if not re.fullmatch(r"[!-~]+", key.get_secret_value()):
            raise ValueError(
                "LEADPILOT_LLM_API_KEY must contain a single ASCII API key"
            )
        if safe_model_name(configuration.model) is None:
            raise ValueError(
                "Set LEADPILOT_LLM_MODEL to a model that supports Chat Completions JSON mode"
            )
        self.provider = configuration.provider
        self.model = configuration.model
        self.reasoning_effort = configuration.reasoning_effort
        self._key = key
        self._transport = transport
        self._endpoint = {
            "openai": OPENAI_ENDPOINT,
            "mistral": MISTRAL_ENDPOINT,
            "openrouter": OPENROUTER_ENDPOINT,
        }[self.provider]

    def extract(self, request: ExtractionRequest) -> ModelResponse:
        return asyncio.run(self._extract(request))

    async def _extract(self, request: ExtractionRequest) -> ModelResponse:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.data_json},
            ],
            "response_format": {"type": "json_object"},
        }
        if self.provider in {"mistral", "openrouter"}:
            payload["max_tokens"] = 1800
            payload["temperature"] = 0
            if self.provider == "openrouter" and self.reasoning_effort is not None:
                payload["reasoning"] = {"effort": self.reasoning_effort}
        else:
            payload["max_completion_tokens"] = 1800
            payload["store"] = False
        try:
            async with asyncio.timeout(request.timeout_seconds):
                async with httpx.AsyncClient(
                    transport=self._transport,
                    trust_env=False,
                    timeout=request.timeout_seconds,
                ) as client:
                    async with client.stream(
                        "POST",
                        self._endpoint,
                        json=payload,
                        headers={
                            "Authorization": f"Bearer {self._key.get_secret_value()}"
                        },
                    ) as reply:
                        if reply.status_code in (408, 429) or reply.status_code >= 500:
                            raise ProviderFailure(
                                "provider_unavailable", retryable=True
                            )
                        if reply.status_code in (401, 403):
                            raise ProviderFailure("provider_auth")
                        if reply.status_code != 200:
                            raise ProviderFailure("provider_request_rejected")
                        body = bytearray()
                        async for chunk in reply.aiter_bytes():
                            if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise ProviderFailure("provider_response_invalid")
                            body.extend(chunk)
        except (TimeoutError, httpx.TimeoutException):
            raise ProviderFailure("provider_timeout", retryable=True) from None
        except httpx.TransportError:
            raise ProviderFailure("provider_unavailable", retryable=True) from None
        return parse_openai_response(body, self.model)


def parse_openai_response(
    body: bytes | bytearray, configured_model: str
) -> ModelResponse:
    try:
        data = json.loads(body)
        choice = data["choices"][0]
        message = choice["message"]
        metrics = data.get("usage") or {}
        prompt, completion = (
            metrics.get("prompt_tokens"),
            metrics.get("completion_tokens"),
        )
        usage = (
            TokenUsage(prompt, completion)
            if all(type(value) is int and value >= 0 for value in (prompt, completion))
            else None
        )
        model = safe_model_name(data.get("model")) or configured_model
        if message.get("refusal") or choice.get("finish_reason") == "content_filter":
            raise ProviderFailure("provider_refusal", usage=usage, model=model)
        if choice.get("finish_reason") == "length":
            # Let content validation request its one repair with a more concise answer.
            return ModelResponse("", model, usage)
        if choice.get("finish_reason") != "stop" or not isinstance(
            message.get("content"), str
        ):
            raise ProviderFailure("provider_response_invalid", usage=usage, model=model)
        return ModelResponse(message["content"], model, usage)
    except (
        ValueError,
        AttributeError,
        KeyError,
        IndexError,
        TypeError,
        RecursionError,
    ):
        raise ProviderFailure("provider_response_invalid") from None
