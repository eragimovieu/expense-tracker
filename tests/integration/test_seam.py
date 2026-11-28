"""Cross-seam integration test, run against the real compose stack (ADR-9):

    docker compose up -d --build
    pip install pytest requests
    pytest tests/integration

It goes through the real HTTP call from budgets to expenses, then stops the
expenses container and checks that budgets degrades instead of failing.
"""
import os
import subprocess
import time
import uuid

import pytest
import requests

EXPENSES = os.environ.get("EXPENSES_URL", "http://localhost:8001")
BUDGETS = os.environ.get("BUDGETS_URL", "http://localhost:8002")
MONTH = "2026-11"


def wait_until_healthy(base_url, seconds=180):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if requests.get(f"{base_url}/health", timeout=5).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(3)
    pytest.fail(f"{base_url} never became healthy")


@pytest.fixture(scope="module", autouse=True)
def stack():
    wait_until_healthy(EXPENSES)
    wait_until_healthy(BUDGETS)
    yield
    subprocess.run(["docker", "compose", "start", "expenses"], check=False)


def test_budget_status_includes_spending_from_the_expenses_service():
    category = f"seam-{uuid.uuid4().hex[:8]}"  # unique, so reruns don't interfere
    for amount in ("30", "15,50"):
        response = requests.post(
            f"{EXPENSES}/api/expenses",
            json={"amount": amount, "category": category, "spent_on": f"{MONTH}-10"},
            timeout=10,
        )
        assert response.status_code == 201
    requests.post(
        f"{BUDGETS}/api/budgets", json={"category": category, "monthly_limit": "50"}, timeout=10
    ).raise_for_status()

    report = requests.get(f"{BUDGETS}/api/budgets/status?month={MONTH}", timeout=10).json()

    assert report["spending_available"] is True
    row = next(r for r in report["budgets"] if r["category"] == category)
    assert row["spent_cents"] == 4550
    assert row["status"] == "warning"  # 91% of 50


def test_budgets_degrades_when_expenses_is_stopped():
    subprocess.run(["docker", "compose", "stop", "expenses"], check=True)

    started = time.time()
    response = requests.get(f"{BUDGETS}/api/budgets/status?month={MONTH}", timeout=15)

    assert response.status_code == 200
    assert response.json()["spending_available"] is False
    assert time.time() - started < 6  # the 3 s timeout, not a hung request
    assert requests.get(f"{BUDGETS}/health", timeout=5).status_code == 200  # own state only
