"""The budgets table against a real SQL Server database with the real migrations."""
import pytest

import service
from utils import ValidationError


def test_set_budget_creates_then_updates(conn):
    service.set_budget(conn, " Groceries ", "300")
    service.set_budget(conn, "groceries", "320,50")
    budgets = service.list_budgets(conn)
    assert len(budgets) == 1
    assert budgets[0]["category"] == "groceries"
    assert budgets[0]["monthly_limit_cents"] == 32050
    assert budgets[0]["warning_percent"] == 80


def test_updating_the_limit_keeps_a_custom_warning_percent(conn):
    service.set_budget(conn, "coffee", "40", warning_percent=50)
    saved = service.set_budget(conn, "coffee", "45")
    assert saved == {"category": "coffee", "monthly_limit_cents": 4500, "warning_percent": 50}


@pytest.mark.parametrize(("category", "limit"), [("", "300"), ("rent", "0"), ("rent", "-5")])
def test_invalid_budget_is_not_saved(conn, category, limit):
    with pytest.raises(ValidationError):
        service.set_budget(conn, category, limit)
    assert service.list_budgets(conn) == []


def test_delete_budget(conn):
    service.set_budget(conn, "rent", "500")
    (budget,) = service.list_budgets(conn)
    assert service.delete_budget(conn, budget["id"]) is True
    assert service.delete_budget(conn, budget["id"]) is False


def test_status_report_with_and_without_spending(conn):
    service.set_budget(conn, "groceries", "100")
    full = service.status_report(conn, "2026-11", {"groceries": 8000, "taxi": 500})
    assert full["spending_available"] is True
    assert full["budgets"][0]["status"] == "warning"
    assert full["unbudgeted"] == {"taxi": 500}

    degraded = service.status_report(conn, "2026-11", None)
    assert degraded["spending_available"] is False
    assert degraded["budgets"][0]["status"] == "unknown"
    assert degraded["unbudgeted"] == {}
