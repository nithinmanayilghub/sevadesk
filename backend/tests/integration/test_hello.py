# Integration tests: the hello endpoint reads from a real, migrated Postgres.
from sqlalchemy import inspect

from app.core.db import get_engine


def test_hello_reads_value_from_database(client):
    response = client.get("/api/v1/hello")
    assert response.status_code == 200
    assert response.json() == {"message": "Namaste from SevaDesk", "version": "test-1"}


def test_migration_creates_expected_tables(client):
    tables = set(inspect(get_engine()).get_table_names())
    assert tables == {
        "alembic_version",
        "app_meta",
        "businesses",
        "users",
        "sessions",
        "memberships",
        "invites",
        "services",
        "working_hours",
        "closed_days",
        "customers",
        "visitor_tokens",
        "conversations",
        "messages",
        "bookings",
        "price_quotes",
        "saved_answers",
    }


def test_openapi_schema_lists_hello(client):
    schema = client.get("/api/openapi.json").json()
    assert "/api/v1/hello" in schema["paths"]
