"""The HTTP layer through Flask's test client. The expenses service is
replaced by a stub (monkeypatched fetch_totals), so these tests don't need it."""
import expenses_client


def test_health(client):
    assert client.get("/health").get_json() == {"status": "ok", "db": "ok", "version": "test"}


def test_status_uses_the_spending_from_expenses(client, monkeypatch):
    def spent(url, month, timeout):
        return {"rent": 51000}

    monkeypatch.setattr(expenses_client, "fetch_totals", spent)
    client.post("/api/budgets", json={"category": "Rent", "monthly_limit": "500"})

    report = client.get("/api/budgets/status?month=2026-11").get_json()

    assert report["spending_available"] is True
    assert report["budgets"][0]["status"] == "over"
    assert report["budgets"][0]["remaining_cents"] == -1000


def test_status_degrades_when_expenses_is_down(client, monkeypatch):
    def down(url, month, timeout):
        raise expenses_client.ExpensesUnavailable("stopped")

    monkeypatch.setattr(expenses_client, "fetch_totals", down)
    client.post("/api/budgets", json={"category": "rent", "monthly_limit": "500"})

    response = client.get("/api/budgets/status?month=2026-11")

    assert response.status_code == 200
    assert response.get_json()["spending_available"] is False
    assert response.get_json()["budgets"][0]["limit_cents"] == 50000


def test_save_and_delete_budget(client):
    saved = client.post("/api/budgets", json={"category": "coffee", "monthly_limit": "40"})
    assert saved.get_json() == {
        "category": "coffee",
        "monthly_limit_cents": 4000,
        "warning_percent": 80,
    }
    custom = client.post(
        "/api/budgets", json={"category": "coffee", "monthly_limit": "40", "warning_percent": 50}
    )
    assert custom.get_json()["warning_percent"] == 50
    bad = client.post(
        "/api/budgets", json={"category": "coffee", "monthly_limit": "40", "warning_percent": 0}
    )
    assert bad.status_code == 400
    assert client.post("/api/budgets", json=["not", "an", "object"]).status_code == 400
    assert client.delete("/api/budgets/999999").status_code == 404
