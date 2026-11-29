"""Business logic of the budgets service.

This is the only code that reads or writes the budgets table. Spending comes
in as a {category: cents} dict that the route got from the expenses service
(expenses_client.py). Nothing in this file makes HTTP calls, so the rules can
be tested with a plain dict.
"""
from utils import ValidationError, normalize_category, parse_amount

DEFAULT_WARNING_PERCENT = 80  # same as the database default (migration 002)


def parse_warning_percent(value):
    """None means 'not given'. Otherwise a whole number from 1 to 100."""
    if value is None or value == "":
        return None
    try:
        percent = int(str(value).strip())
    except ValueError:
        raise ValidationError("Warning percent must be a whole number.") from None
    if not 1 <= percent <= 100:
        raise ValidationError("Warning percent must be between 1 and 100.")
    return percent


def set_budget(conn, category, monthly_limit, warning_percent=None):
    """Create a budget for a category, or change it if it exists. Without a
    warning_percent, a new budget gets the default (80) and an existing one
    keeps the one it has."""
    category = normalize_category(category)
    limit_cents = parse_amount(monthly_limit)
    percent = parse_warning_percent(warning_percent)
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE budgets SET monthly_limit_cents = %s, "
        "warning_percent = COALESCE(%s, warning_percent) WHERE category = %s",
        (limit_cents, percent, category),
    )
    if cursor.rowcount == 0:
        cursor.execute(
            "INSERT INTO budgets (category, monthly_limit_cents, warning_percent) "
            "VALUES (%s, %s, %s)",
            (category, limit_cents, percent or DEFAULT_WARNING_PERCENT),
        )
    conn.commit()
    cursor.execute(
        "SELECT category, monthly_limit_cents, warning_percent FROM budgets WHERE category = %s",
        (category,),
    )
    return dict(cursor.fetchone())


def list_budgets(conn):
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, category, monthly_limit_cents, warning_percent FROM budgets ORDER BY category"
    )
    return [dict(row) for row in cursor.fetchall()]


def delete_budget(conn, budget_id):
    """Return True if something was deleted, False if the id didn't exist."""
    cursor = conn.cursor()
    cursor.execute("DELETE FROM budgets WHERE id = %s", (budget_id,))
    deleted = cursor.rowcount == 1
    conn.commit()
    return deleted


def classify(spent_cents, limit_cents, warning_percent=DEFAULT_WARNING_PERCENT):
    """'ok' below the warning percent (80 by default), 'warning' from there up
    to exactly the limit, 'over' above it. Whole-number maths, no floats."""
    if spent_cents > limit_cents:
        return "over"
    if spent_cents * 100 >= limit_cents * warning_percent:
        return "warning"
    return "ok"


def budget_status(budgets, totals):
    """One row per budget: limit, spent, remaining, percentage used and status.
    A category with no spending this month counts as 0."""
    rows = []
    for budget in budgets:
        limit_cents = budget["monthly_limit_cents"]
        spent_cents = totals.get(budget["category"], 0)
        warning_percent = budget.get("warning_percent", DEFAULT_WARNING_PERCENT)
        rows.append(
            {
                "id": budget["id"],
                "category": budget["category"],
                "limit_cents": limit_cents,
                "spent_cents": spent_cents,
                "remaining_cents": limit_cents - spent_cents,
                "percent_used": round(spent_cents * 100 / limit_cents),
                "warning_percent": warning_percent,
                "status": classify(spent_cents, limit_cents, warning_percent),
            }
        )
    return rows


def limits_only(budgets):
    """What the user gets when the expenses service can't be reached: the
    limits, which are this service's own data, with spending left empty."""
    return [
        {
            "id": budget["id"],
            "category": budget["category"],
            "limit_cents": budget["monthly_limit_cents"],
            "spent_cents": None,
            "remaining_cents": None,
            "percent_used": None,
            "warning_percent": budget.get("warning_percent", DEFAULT_WARNING_PERCENT),
            "status": "unknown",
        }
        for budget in budgets
    ]


def unbudgeted_spending(budgets, totals):
    """Categories with spending this month but no budget, e.g. {'taxi': 1200}."""
    budgeted = {budget["category"] for budget in budgets}
    return {category: cents for category, cents in totals.items() if category not in budgeted}


def status_report(conn, month, totals):
    """Everything the budgets page shows for one month. totals is None when
    the expenses service didn't answer (ADR-6)."""
    budgets = list_budgets(conn)
    if totals is None:
        return {
            "month": month,
            "spending_available": False,
            "budgets": limits_only(budgets),
            "unbudgeted": {},
        }
    return {
        "month": month,
        "spending_available": True,
        "budgets": budget_status(budgets, totals),
        "unbudgeted": unbudgeted_spending(budgets, totals),
    }
