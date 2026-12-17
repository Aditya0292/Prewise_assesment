from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from app.action_policy import POLICY

LOCAL_HOSTS = {"127.0.0.1", "::1"}
POSTGRES_DRIVER = "postgresql+psycopg2"


def local_database_url(raw_url: str) -> URL:
    try:
        url = make_url(raw_url)
    except (ArgumentError, ValueError):
        raise ValueError("Invalid PostgreSQL database URL") from None
    if (
        url.drivername != POSTGRES_DRIVER
        or url.host not in LOCAL_HOSTS
        or not url.port
        or not url.database
        or not url.username
        or url.query
    ):
        raise ValueError(
            "Expected a local PostgreSQL URL with an explicit port, user and database"
        )
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LEADPILOT_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    mode: Literal["offline", "benchmark", "sandbox"] = "offline"
    database_url: SecretStr = SecretStr(
        "postgresql+psycopg2://leadpilot:local-dev-only@127.0.0.1:55432/leadpilot"
    )
    live_enabled: bool = False
    simulator_token: SecretStr | None = None
    reviewer_tokens: dict[UUID, SecretStr] = Field(default_factory=dict)
    policy_admin_ids: set[UUID] = Field(default_factory=set)
    automation_paused: bool = False
    intake_rate_limit: Annotated[int, Field(ge=1)] = 120
    intake_rate_window_seconds: Annotated[int, Field(ge=1, le=3_600)] = 60
    clarification_no_reply_hours: Annotated[int, Field(ge=1, le=168)] = POLICY[
        "limits"
    ]["clarification_no_reply_hours"]

    @model_validator(mode="after")
    def validate_mode(self) -> "Settings":
        if self.mode != "offline" or self.live_enabled:
            raise ValueError(
                "This release supports offline mode with live adapters disabled"
            )
        local_database_url(self.database_url.get_secret_value())
        if not self.policy_admin_ids <= self.reviewer_tokens.keys():
            raise ValueError("Policy administrators must have reviewer credentials")
        tokens = [token.get_secret_value() for token in self.reviewer_tokens.values()]
        if self.simulator_token is not None:
            tokens.append(self.simulator_token.get_secret_value())
        if len(tokens) != len(set(tokens)) or any(
            not token.strip() for token in tokens
        ):
            raise ValueError(
                "Intake and reviewer credentials must be distinct and nonempty"
            )
        return self
