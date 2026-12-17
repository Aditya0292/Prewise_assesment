from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from app.settings import Settings, local_database_url

INITIAL_REVISION = "0001_foundation"
SCHEMA_REVISION = "0007_bonus"


def database_engine(settings: Settings) -> Engine:
    url = local_database_url(settings.database_url.get_secret_value())
    return create_engine(
        url,
        connect_args={
            "hostaddr": url.host,
            "sslmode": "disable",
            "connect_timeout": 2,
            "options": "-c timezone=UTC -c statement_timeout=2000",
        },
        hide_parameters=True,
        pool_pre_ping=True,
    )
