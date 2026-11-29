"""Migration 002 changes a table that already holds data. This replays it the
way it happens on Azure: a database on 001 with real rows, then the service
starts with 002 added (ADR-7, ADR-9)."""
import os
import shutil

import pymssql
import pytest

import db
from migrate import MIGRATIONS_DIR, run_migrations

MIGRATION_DB = "budgets_migration_test"


@pytest.fixture
def fresh_conn(database_url):
    admin = db.parse_database_url(database_url)
    admin["database"] = "master"
    conn = pymssql.connect(**admin, autocommit=True)
    cursor = conn.cursor()
    cursor.execute(f"IF DB_ID('{MIGRATION_DB}') IS NOT NULL DROP DATABASE {MIGRATION_DB}")
    cursor.execute(f"CREATE DATABASE {MIGRATION_DB}")
    conn.close()
    connection = db.connect(database_url.rsplit("/", 1)[0] + "/" + MIGRATION_DB)
    yield connection
    connection.close()


def test_002_keeps_existing_budgets_and_gives_them_80(fresh_conn, tmp_path):
    only_001 = tmp_path / "migrations"
    only_001.mkdir()
    shutil.copy(os.path.join(MIGRATIONS_DIR, "001_init.sql"), only_001)
    assert run_migrations(fresh_conn, str(only_001)) == ["001_init.sql"]

    cursor = fresh_conn.cursor()
    for category, cents in [("groceries", 30000), ("rent", 50000)]:
        cursor.execute(
            "INSERT INTO budgets (category, monthly_limit_cents) VALUES (%s, %s)", (category, cents)
        )
    fresh_conn.commit()

    assert run_migrations(fresh_conn) == ["002_add_warning_percent.sql"]

    cursor.execute(
        "SELECT category, monthly_limit_cents, warning_percent FROM budgets ORDER BY category"
    )
    assert cursor.fetchall() == [
        {"category": "groceries", "monthly_limit_cents": 30000, "warning_percent": 80},
        {"category": "rent", "monthly_limit_cents": 50000, "warning_percent": 80},
    ]
    assert run_migrations(fresh_conn) == []  # a second start applies nothing
