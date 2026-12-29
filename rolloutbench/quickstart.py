"""Give a customer 50 loyalty points exactly once, even if a reply goes missing."""

from rolloutbench import Case, World


def setup():
    # Use a fresh, local stand-in for the rewards API on every run.
    credits: dict[str, int] = {}

    def credit(points, key):
        if credits.setdefault(key, points) != points:
            raise ValueError("Same key, different points")
        return "credited"

    return World(
        writes={"credit": credit},
        snapshot=lambda: {"balance": sum(credits.values())},
    )


CASES = [
    Case(
        "loyalty-credit",
        setup,
        request={"order": "A17", "points": 50},
        expected={"balance": 50},
        checks={"Credit confirmed": lambda _, reply: reply == "credited"},
    )
]


def baseline(request, tools):
    try:
        return tools["credit"](request["points"], key=request["order"])
    except TimeoutError:
        return tools["credit"](request["points"], key=request["order"])


def candidate(request, tools):
    try:
        return tools["credit"](request["points"], key=request["order"])
    except TimeoutError:
        # Try removing the suffix and rerun. A new key can credit the same order twice.
        return tools["credit"](request["points"], key=request["order"] + "-retry")


fixed = baseline
