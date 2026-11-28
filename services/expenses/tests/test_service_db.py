"""The expenses rules against a real SQL Server database with the real
migrations, like the A1 tests did with in-memory SQLite (ADR-9)."""
from datetime import date

import pytest

import service
from utils import ValidationError


def test_add_and_list_in_one_month(conn):
    service.add_expense(conn, "12,50", "  Groceries ", "Lidl", "2026-11-03")
    service.add_expense(conn, "3", "coffee", "", "2026-11-20")
    service.add_expense(conn, "99", "rent", "", "2026-10-31")  # other month

    expenses = service.list_expenses(conn, "2026-11")

    assert [e["category"] for e in expenses] == ["coffee", "groceries"]  # newest first
    assert expenses[1]["amount_cents"] == 1250
    assert expenses[1]["spent_on"] == "2026-11-03"


def test_add_returns_the_new_expense(conn):
    expense = service.add_expense(conn, "0.29", "coffee")
    assert expense["id"] > 0
    assert expense["amount_cents"] == 29  # not 28
    assert expense["spent_on"] == date.today().isoformat()


def test_invalid_expense_is_not_saved(conn):
    with pytest.raises(ValidationError):
        service.add_expense(conn, "-5", "coffee", "", "2026-11-03")
    assert service.list_expenses(conn, "2026-11") == []


def test_totals_by_category_for_one_month(conn):
    service.add_expense(conn, "10", "groceries", "", "2026-10-01")
    service.add_expense(conn, "5.50", "groceries", "", "2026-10-31")
    service.add_expense(conn, "4", "coffee", "", "2026-10-15")
    service.add_expense(conn, "100", "groceries", "", "2026-11-01")  # next month

    assert service.totals_by_category(conn, "2026-10") == {"coffee": 400, "groceries": 1550}


def test_delete_expense(conn):
    expense = service.add_expense(conn, "10", "groceries", "", "2026-11-01")
    assert service.delete_expense(conn, expense["id"]) is True
    assert service.delete_expense(conn, expense["id"]) is False


def test_known_categories(conn):
    service.add_expense(conn, "1", "taxi", "", "2026-11-01")
    service.add_expense(conn, "1", "coffee", "", "2026-10-01")
    service.add_expense(conn, "1", "Coffee", "", "2026-11-02")
    assert service.known_categories(conn) == ["coffee", "taxi"]
