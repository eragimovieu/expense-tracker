"""The HTTP layer through Flask's test client, against the test database."""


def test_health_reads_and_writes_the_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "db": "ok", "version": "test"}


def test_add_list_totals_delete(client):
    added = client.post(
        "/api/expenses",
        json={"amount": "42,30", "category": "Groceries", "spent_on": "2026-11-05"},
    )
    assert added.status_code == 201
    expense_id = added.get_json()["id"]

    listed = client.get("/api/expenses?month=2026-11").get_json()
    assert [e["id"] for e in listed["expenses"]] == [expense_id]

    totals = client.get("/api/expenses/totals?month=2026-11").get_json()
    assert totals == {"month": "2026-11", "totals": {"groceries": 4230}}

    assert client.delete(f"/api/expenses/{expense_id}").status_code == 204
    assert client.delete(f"/api/expenses/{expense_id}").status_code == 404


def test_bad_input_is_a_400_with_a_message(client):
    response = client.post("/api/expenses", json={"amount": "abc", "category": "x"})
    assert response.status_code == 400
    assert "number" in response.get_json()["error"]
    assert client.get("/api/expenses?month=2026-13").status_code == 400


def test_cors_only_for_the_ui_origin(client):
    ok = client.get("/api/expenses/categories", headers={"Origin": "http://localhost:8080"})
    other = client.get("/api/expenses/categories", headers={"Origin": "https://evil.example"})
    assert ok.headers["Access-Control-Allow-Origin"] == "http://localhost:8080"
    assert "Access-Control-Allow-Origin" not in other.headers
