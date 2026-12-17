import os
import socket
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.runtime import FakeCalendar, FakeMessenger, FakeModel
from app.settings import local_database_url

ROOT = Path(__file__).resolve().parents[1]
TEST_SETTING = "LEADPILOT_TEST_DATABASE_URL"
TEST_DATABASE = "leadpilot_test"


def validated_test_database_url(raw_url):
    if not raw_url:
        raise ValueError(
            f"Set {TEST_SETTING} using the test database quickstart in README.md"
        )
    url = local_database_url(raw_url)
    if url.database != TEST_DATABASE or url.username != TEST_DATABASE:
        raise ValueError("Test database and role must both be named leadpilot_test")
    return url


@pytest.fixture(autouse=True)
def block_outbound_network(monkeypatch):
    def require_loopback(address):
        if address not in {"127.0.0.1", "::1"}:
            pytest.fail(
                "Only numeric loopback addresses are permitted in the default suite"
            )

    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    sendto = socket.socket.sendto
    getaddrinfo = socket.getaddrinfo

    def local_connect(sock, address):
        require_loopback(address[0])
        return connect(sock, address)

    def local_connect_ex(sock, address):
        require_loopback(address[0])
        return connect_ex(sock, address)

    def local_sendto(sock, data, *args):
        require_loopback(args[-1][0])
        return sendto(sock, data, *args)

    def local_getaddrinfo(host, *args, **kwargs):
        require_loopback(host)
        return getaddrinfo(host, *args, **kwargs)

    # Windows asyncio uses loopback for socketpair. The libpq engine validates its own address.
    monkeypatch.setattr(socket.socket, "connect", local_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", local_connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", local_sendto)
    monkeypatch.setattr(socket, "getaddrinfo", local_getaddrinfo)


def migrate(engine, revision="head"):
    config = Config(ROOT / "alembic.ini")
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


@pytest.fixture
def new_test_schema():
    raw_url = os.environ.get(TEST_SETTING)
    if raw_url is None:
        raw_url = dotenv_values(ROOT / ".env", interpolate=False).get(TEST_SETTING)
    try:
        url = validated_test_database_url(raw_url)
    except ValueError as exc:
        pytest.fail(str(exc), pytrace=False)

    @contextmanager
    def create_schema():
        schema = f"lp_test_{uuid4().hex}"
        connect_args = {
            "hostaddr": url.host,
            "sslmode": "disable",
            "connect_timeout": 2,
        }
        admin = create_engine(
            url, connect_args=connect_args, poolclass=NullPool, hide_parameters=True
        )
        try:
            try:
                with admin.begin() as connection:
                    identity = connection.execute(
                        text("SELECT current_database(), current_user")
                    ).one()
                    if tuple(identity) != (TEST_DATABASE, TEST_DATABASE):
                        pytest.fail(
                            "Connected database or role is not the designated test identity"
                        )
                    connection.execute(text(f"CREATE SCHEMA {schema}"))
            except SQLAlchemyError:
                pytest.fail(
                    "Disposable PostgreSQL is unavailable. See README.md for test setup.",
                    pytrace=False,
                )

            engine = create_engine(
                url,
                connect_args={
                    **connect_args,
                    "options": f"-c timezone=UTC -c search_path={schema}",
                },
                poolclass=NullPool,
                hide_parameters=True,
            )
            try:
                yield engine, schema
            finally:
                engine.dispose()
                with admin.begin() as connection:
                    connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        finally:
            admin.dispose()

    return create_schema


@pytest.fixture
def migrated_database(new_test_schema):
    with new_test_schema() as (engine, schema):
        migrate(engine)
        yield engine, schema


@pytest.fixture
def sessions(migrated_database):
    engine, _ = migrated_database

    def open_session():
        return Session(engine)

    return open_session


@pytest.fixture
def clock():
    return lambda: datetime(2030, 1, 7, 3, 30, tzinfo=UTC)


@pytest.fixture
def fakes():
    return FakeModel(), FakeCalendar(), FakeMessenger()
