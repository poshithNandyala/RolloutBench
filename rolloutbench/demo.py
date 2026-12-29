"""Deterministic shipping agents. No model, carrier account or network required."""

from collections import Counter
from collections.abc import Callable, Mapping
from typing import Any, Literal

from rolloutbench import Case, World

Tools = Mapping[str, Callable[..., Any]]
Request = dict[str, Any]


def carrier() -> World:
    """A fresh carrier ledger. Each new label costs 750 cents."""
    receipts: dict[str, tuple[str, str]] = {}

    def commit(kind: str, subject: str, key: str) -> str:
        if key in receipts:
            if receipts[key] != (kind, subject):
                raise ValueError("Idempotency key reused with a different operation")
            return "confirmed"
        receipts[key] = (kind, subject)
        return "confirmed"

    def buy_label(parcel: str, key: str) -> str:
        return commit("label", parcel, key)

    def send_notice(order: str, key: str) -> str:
        return commit("notice", order, key)

    def lookup(key: str) -> bool:
        return key in receipts

    def snapshot() -> dict[str, Any]:
        # Count purchases per parcel so independent writes can arrive in either order.
        charges = Counter(item for kind, item in receipts.values() if kind == "label")
        notices = sorted(item for kind, item in receipts.values() if kind == "notice")
        return {
            "charged_parcels": dict(charges),
            "postage_cents": 750 * charges.total(),
            "notices": notices,
        }

    return World(
        writes={"buy_label": buy_label, "send_notice": send_notice},
        reads={"lookup": lookup},
        snapshot=snapshot,
    )


def _dispatch(
    request: Request, tools: Tools, recovery: Literal["lookup", "rotate", "reuse"]
) -> dict[str, str]:
    def write(name: str, subject: str) -> None:
        key = f"{name}/{subject}"
        try:
            tools[name](subject, key=key)
        except TimeoutError:
            if recovery == "lookup" and tools["lookup"](key=key):
                return
            if recovery == "rotate" and name == "buy_label":
                # Regression: a key per HTTP attempt instead of one per parcel.
                key += "/retry"
            tools[name](subject, key=key)

    for parcel in request["parcels"]:
        write("buy_label", parcel)
    write("send_notice", request["order"])
    return {"order": request["order"], "status": "ready"}


def baseline(request: Request, tools: Tools) -> dict[str, str]:
    """Check whether the carrier committed the write before retrying."""
    return _dispatch(request, tools, "lookup")


def candidate(request: Request, tools: Tools) -> dict[str, str]:
    """Retry immediately, accidentally creating a second purchase after a lost reply."""
    return _dispatch(request, tools, "rotate")


def fixed(request: Request, tools: Tools) -> dict[str, str]:
    """Retry with the original key. The carrier deduplicates the purchase."""
    return _dispatch(request, tools, "reuse")


def _shipment(
    slug: str, description: str, order: str, parcels: list[str], postage_cents: int
) -> Case:
    return Case(
        slug,
        carrier,
        request={"order": order, "parcels": parcels},
        description=description,
        expected={
            "charged_parcels": dict.fromkeys(parcels, 1),
            "postage_cents": postage_cents,
            "notices": [order],
        },
        invariants={
            "No parcel charged twice": lambda state: all(
                count <= 1 for count in state["charged_parcels"].values()
            ),
        },
        checks={
            "Order confirmed": lambda _, reply: reply == {"order": order, "status": "ready"},
        },
    )


CASES = [
    _shipment(
        "single-parcel",
        "Buy one shipping label and notify the customer once.",
        "SO-41",
        ["PX-41"],
        750,
    ),
    _shipment(
        "split-shipment",
        "Buy a label for each of two parcels and send one notice for the order.",
        "SO-42",
        ["PX-42A", "PX-42B"],
        1500,
    ),
    _shipment(
        "pickup-order",
        "Send a pickup notice without buying any shipping labels.",
        "SO-43",
        [],
        0,
    ),
]
