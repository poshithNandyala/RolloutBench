"""Check the reference fixtures as well as the failures the demos promise to catch."""

from collections import Counter

import pytest

from rolloutbench import compare, demo, quickstart


def test_shipping_matrix_catches_three_duplicate_purchases():
    report = compare(demo.CASES, baseline=demo.baseline, candidate=demo.candidate)
    assert not report.ok
    rows = report.to_dict()["rows"]
    # Control + one timeout on either side of each write, including the second label.
    assert Counter(row["case"] for row in rows) == {
        "single-parcel": 5,
        "split-shipment": 7,
        "pickup-order": 3,
    }
    assert Counter(row["change"] for row in rows) == {"stable": 12, "regression": 3}
    duplicates: list[str] = []
    for row in rows:
        # A response-only evaluation misses every regression in this release.
        assert row["baseline"]["output"] == row["candidate"]["output"]
        if row["change"] == "regression":
            old = row["baseline"]["state"]
            new = row["candidate"]["state"]
            assert new["postage_cents"] == old["postage_cents"] + 750
            assert old["notices"] == new["notices"]
            extra = Counter(new["charged_parcels"]) - Counter(old["charged_parcels"])
            duplicates.extend(extra.elements())
    assert sorted(duplicates) == ["PX-41", "PX-42A", "PX-42B"]


def test_stable_keys_fix_every_failure_without_a_lookup():
    result = compare(demo.CASES, baseline=demo.baseline, candidate=demo.fixed)
    assert result.ok
    assert len(result.rows) == 15
    for row in result.to_dict()["rows"]:
        assert row["change"] == "stable"
        assert all(event["kind"] == "write" for event in row["candidate"]["events"])


def test_carrier_accepts_retries_but_rejects_conflicting_payloads():
    world = demo.carrier()
    buy = world.writes["buy_label"]
    assert buy("parcel", key="intent") == buy("parcel", key="intent")
    with pytest.raises(ValueError, match="different operation"):
        buy("other", key="intent")
    with pytest.raises(ValueError, match="different operation"):
        world.writes["send_notice"]("parcel", key="intent")
    assert world.snapshot() == {
        "charged_parcels": {"parcel": 1},
        "postage_cents": 750,
        "notices": [],
    }
    assert demo.carrier().snapshot()["postage_cents"] == 0


def test_quickstart_double_credit_and_repair():
    result = compare(quickstart.CASES, baseline=quickstart.baseline, candidate=quickstart.candidate)
    assert not result.ok
    rows = result.to_dict()["rows"]
    assert len(rows) == 3
    assert all(row["baseline"]["state"] == {"balance": 50} for row in rows)
    assert sorted(row["candidate"]["state"]["balance"] for row in rows) == [50, 50, 100]
    assert compare(quickstart.CASES, baseline=quickstart.baseline, candidate=quickstart.fixed).ok
