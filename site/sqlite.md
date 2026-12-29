# Check a SQLite transaction

A customer confirms an order. An application updates the order and adds an event to a queue in the same transaction. If the response disappears after the commit, can the client retry without queuing a second email?

## Run the example

Start in an [installed checkout](../#work-from-a-checkout). Each run creates and closes a separate in-memory SQLite database. The example sends no email.

```sh
rolloutbench check examples/sqlite_outbox.py --include-values --out .runs/sqlite
```

Open `.runs/sqlite/report.html` or [view the generated example report](../../reports/sqlite/).

## What to inspect

Select **Fixes** and open **Trace**. Both versions update the order to `confirmed`. Only the original retry adds a second notification.

| Observation | Original | Repaired |
| --- | --- | --- |
| Order status | confirmed | confirmed |
| Events queued after the lost reply | 2 | 1 |
| Agent response | confirmed | confirmed |

The [SQLite fixture](../examples/sqlite_outbox.py) checks both fields. It also checks that the notification count never exceeds one after any tool call, even if a later step would repair it.

## Apply this to your system

Use a [managed test world](../guide/#connect-an-existing-agent) for each trial. Give repeated requests for the same operation a stable key. Record both the final entity and its outgoing events in the snapshot so the test can see duplicates.
