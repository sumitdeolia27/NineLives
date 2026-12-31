import sqlite3
from pathlib import Path

import pytest
from prometheus_client import CollectorRegistry

from ninelives.autopilot.metrics import RecordMetrics
from ninelives.clouds import Notice, Pool, Server
from ninelives.fakecloud.cloud import PRICES
from ninelives.records import Records

HOUR = 3600


@pytest.mark.parametrize(
    ("on_demand", "spot", "actual", "saved"),
    [(1, 3, 46_700, "47.9%"), (2, 2, 61_000, "31.9%"), (4, 0, 89_600, "0.0%")],
)
def test_the_savings_table_in_the_specification(
    on_demand: int, spot: int, actual: int, saved: str
) -> None:
    servers = [Server(f"d{n}", Pool.ON_DEMAND) for n in range(on_demand)]
    servers += [Server(f"s{n}", Pool.SPOT) for n in range(spot)]
    records = Records(":memory:")
    records.saw(0, servers, set(), [], set(), PRICES)
    cost = records.cost(HOUR)
    assert (cost.actual, cost.all_on_demand) == (actual, 89_600)
    assert f"{cost.saved:.1%}" == saved


def test_the_life_of_a_server_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "test.db"
    a, b = Server("a", Pool.SPOT), Server("b", Pool.SPOT)
    notice = Notice("a", 10, 130)
    records = Records(path)
    records.saw(0, [a], set(), [], set(), PRICES)
    records.saw(5, [a], {"a"}, [], {"a"}, PRICES)
    records.saw(11, [a], {"a"}, [notice], {"a"}, PRICES)
    records.ordered("b")
    records.forced("a")
    records = Records(path)
    records.saw(20, [a, b], {"a"}, [notice], set(), PRICES)
    records.saw(131, [b], {"b"}, [], set(), PRICES)
    db = sqlite3.connect(path)
    assert db.execute("SELECT created, ready, gone FROM servers").fetchall() == [
        (0, 5, 131),
        (20, 131, None),
    ]
    rows = db.execute("SELECT * FROM interruptions").fetchall()
    assert rows == [(1, "a", 10, 130, 20, "b", 1)]
    db.close()


def test_a_sudden_loss_is_recorded_but_a_server_given_back_is_not() -> None:
    records = Records(":memory:")
    servers = [Server("lost", Pool.SPOT), Server("back", Pool.ON_DEMAND)]
    records.saw(0, servers, set(), [], set(), PRICES)
    records.gone("back", 5)
    records.saw(6, [], set(), [], set(), PRICES)
    rows = records._db.execute("SELECT server, notice_time FROM interruptions").fetchall()
    assert rows == [("lost", None)]


def test_a_loss_while_the_autopilot_was_off_is_not_called_sudden(tmp_path: Path) -> None:
    spot = Server("a", Pool.SPOT)
    Records(tmp_path / "test.db").saw(0, [spot], {"a"}, [], set(), PRICES)
    records = Records(tmp_path / "test.db")
    records.saw(500, [], set(), [], set(), PRICES)
    assert records.interruptions() == (0, 0)


def test_the_metrics() -> None:
    records = Records(":memory:")
    home, a, b = Server("home", Pool.ON_DEMAND), Server("a", Pool.SPOT), Server("b", Pool.SPOT)
    notice = Notice("a", 10, 130)
    records.saw(0, [home, a], {"home", "a"}, [], {"a"}, PRICES)
    records.saw(10, [home, a], {"home", "a"}, [notice], {"a"}, PRICES)
    records.ordered("b")
    records.forced("a")
    records.saw(18, [home, a, b], {"home", "a"}, [notice], set(), PRICES)
    registry = CollectorRegistry()
    registry.register(RecordMetrics(records, lambda: 3600))

    def value(name: str, **labels: str) -> float | None:
        return registry.get_sample_value(name, labels)

    assert value("ninelives_servers", pool="on-demand", state="ready") == 1
    assert value("ninelives_servers", pool="spot", state="leaving") == 1
    assert value("ninelives_servers", pool="spot", state="starting") == 1
    assert value("ninelives_servers", pool="spot", state="ready") == 0
    assert value("ninelives_interruptions_total", notice="yes") == 1
    assert value("ninelives_interruptions_total", notice="no") == 0
    assert value("ninelives_drain_seconds_sum") == 8
    assert value("ninelives_drain_seconds_bucket", le="5.0") == 0
    assert value("ninelives_drain_seconds_bucket", le="10.0") == 1
    assert value("ninelives_replacement_seconds_count") == 0
    assert value("ninelives_forced_pods_total") == 1
    records.saw(30, [home, a, b], {"home", "a", "b"}, [notice], set(), PRICES)
    assert value("ninelives_replacement_seconds_sum") == 20
    assert value("ninelives_cost_usd_total", kind="all_on_demand") is not None
