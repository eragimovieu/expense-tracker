"""Fixtures for the tests that need SQL Server.

TEST_DATABASE_URL points at a SQL Server where we may create a database, e.g.
mssql://sa:<password>@localhost:1433/master. CI starts a throwaway SQL Server
container and sets it. Locally, the compose sqlserver works too (see README).
If it isn't set, the database tests are skipped and only the pure tests run.
"""
import os

import pymssql
import pytest

import db
from app import create_app
from migrate import run_migrations

TEST_DB = "expenses_test"


def _test_url():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set, skipping database tests")
    return url.rsplit("/", 1)[0] + "/" + TEST_DB


@pytest.fixture(scope="session")
def database_url():
    """Create the test database once and apply the real migrations to it."""
    url = _test_url()
    admin = db.parse_database_url(url)
    admin["database"] = "master"

    # CREATE DATABASE can't run inside a transaction, hence autocommit.
    conn = pymssql.connect(**admin, autocommit=True)
    conn.cursor().execute(f"IF DB_ID('{TEST_DB}') IS NULL CREATE DATABASE {TEST_DB}")
    conn.close()
    conn = db.connect(url)
    run_migrations(conn)
    conn.close()
    return url


@pytest.fixture
def conn(database_url):
    """A connection to an empty expenses table for each test."""
    connection = db.connect(database_url)
    cursor = connection.cursor()
    cursor.execute("DELETE FROM expenses")
    connection.commit()
    yield connection
    connection.close()


@pytest.fixture
def client(database_url, conn):
    app = create_app(
        {
            "DATABASE_URL": database_url,
            "CORS_ORIGINS": ["http://localhost:8080"],
            "GIT_SHA": "test",
            "EXPENSES_URL": "http://expenses.invalid",
            "EXPENSES_TIMEOUT_S": 1,
        }
    )
    return app.test_client()
