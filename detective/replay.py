"""Offline schema mapping replay on identical synthetic input."""
import json


def replay() -> dict:
    orders = [{"total_cents": amount} for amount in (1205, 4985, 95, 303)]
    expected = 6588
    try:
        sum(order["amount_cents"] for order in orders)
    except KeyError:
        original = "missing amount_cents"
    else:
        original = "published"
    revised = sum(order["total_cents"] for order in orders)
    return {"original": original, "revised_total_cents": revised, "expected_total_cents": expected,
            "passed": original != "published" and revised == expected}


if __name__ == "__main__":
    result = replay()
    print(json.dumps(result, indent=2))
    raise SystemExit(not result["passed"])
