"""Token budgets and usage accounting.

A budget is a token allowance per team per period. The period is either
monthly (from the 1st of the current month, UTC) or daily (from midnight
UTC). Cost figures are estimates from the price table in config.py.
"""

from datetime import datetime, timezone


def estimate_prompt_tokens(messages) -> int:
    """Rough prompt size: about one token per four characters."""
    total = 0
    for message in messages:
        content = message.get("content", "")
        if isinstance(content, str):
            total += max(1, len(content) // 4)
    return total


def period_start(budget_period: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    if budget_period == "daily":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    # monthly is the default
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def period_usage(db, team_id: int, budget_period: str) -> dict:
    """Tokens used by a team in the current period."""
    start = period_start(budget_period).isoformat()
    rows = db.get_usage(team_id=team_id, since=start)
    prompt = sum(r["prompt_tokens"] for r in rows)
    completion = sum(r["completion_tokens"] for r in rows)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "cost_usd_estimate": round(sum(r["cost_usd"] for r in rows), 6),
        "period_start": start,
    }


def remaining_budget(db, team: dict) -> int:
    used = period_usage(db, team["id"], team["budget_period"])["total_tokens"]
    return team["budget_tokens"] - used


def cost_estimate(model: str, prompt_tokens: int, completion_tokens: int,
                  price_table: dict) -> float:
    """USD estimate for one call. Labelled an estimate everywhere it appears."""
    input_price, output_price = price_table.get(model, (0.0, 0.0))
    return (prompt_tokens * input_price + completion_tokens * output_price) / 1_000_000
