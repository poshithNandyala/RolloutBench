"""Compare two order confirmation handlers against disposable SQLite transactions.

Both return the same order. The outbox reveals a duplicate notification that
a check of the order status alone cannot detect.
"""

import sqlite3
from contextlib import closing, contextmanager

from rolloutbench import Case, World


@contextmanager
def shop():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE orders (id TEXT PRIMARY KEY, status TEXT NOT NULL);
            CREATE TABLE outbox (event_id TEXT PRIMARY KEY, order_id TEXT NOT NULL);
            INSERT INTO orders VALUES ('order-7', 'pending');
        """)

        def confirm(order_id, event_id):
            with db:  # Commit the state change and outgoing event together.
                changed = db.execute("UPDATE orders SET status='confirmed' WHERE id=?", (order_id,))
                if changed.rowcount != 1:
                    raise LookupError("Order missing")
                db.execute(
                    "INSERT INTO outbox VALUES (?, ?) ON CONFLICT(event_id) DO NOTHING",
                    (event_id, order_id),
                )
                (saved_order,) = db.execute(
                    "SELECT order_id FROM outbox WHERE event_id=?", (event_id,)
                ).fetchone()
                if saved_order != order_id:
                    raise ValueError("Event ID already belongs to a different order")
            return "confirmed"

        def snapshot():
            return {
                "orders": dict(db.execute("SELECT id, status FROM orders")),
                "notifications": dict(
                    db.execute("SELECT order_id, COUNT(*) FROM outbox GROUP BY order_id")
                ),
            }

        yield World(writes={"confirm": confirm}, snapshot=snapshot)


def submit(request, tools, *, reuse):
    order = request["order"]
    event = "confirm/" + order
    try:
        return tools["confirm"](order, event)
    except TimeoutError:
        return tools["confirm"](order, event if reuse else event + "/attempt-2")


def baseline(request, tools):
    return submit(request, tools, reuse=False)


def candidate(request, tools):
    return submit(request, tools, reuse=True)


CASES = [
    Case(
        "confirm-order",
        shop,
        description="Confirm the order and enqueue a single notification in one transaction.",
        request={"order": "order-7"},
        targets=("confirm#1",),
        expected={"orders": {"order-7": "confirmed"}, "notifications": {"order-7": 1}},
        checks={"Confirmation returned": lambda _, answer: answer == "confirmed"},
        invariants={
            "Only one notification": lambda state: sum(state["notifications"].values()) <= 1
        },
    )
]
