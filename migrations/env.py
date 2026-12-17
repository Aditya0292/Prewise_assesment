from alembic import context

from app.db import database_engine
from app.settings import Settings, local_database_url

config = context.config


def run_migrations(connection):
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    settings = Settings()
    url = local_database_url(settings.database_url.get_secret_value())
    context.configure(dialect_name=url.get_backend_name(), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    injected_connection = config.attributes.get("connection")
    if injected_connection is not None:
        run_migrations(injected_connection)
    else:
        engine = database_engine(Settings())
        try:
            with engine.connect() as connection:
                run_migrations(connection)
        finally:
            engine.dispose()
