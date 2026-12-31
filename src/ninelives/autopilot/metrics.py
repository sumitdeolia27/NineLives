"""The numbers for Prometheus. They all come from the records, so a restart does not reset them."""

from collections.abc import Callable, Iterable

from prometheus_client.core import (
    CounterMetricFamily,
    GaugeMetricFamily,
    HistogramMetricFamily,
)
from prometheus_client.registry import Collector

from ninelives.clouds import Pool
from ninelives.records import STATES, Records

BUCKETS = (1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300)
Metric = CounterMetricFamily | GaugeMetricFamily | HistogramMetricFamily


class RecordMetrics(Collector):
    def __init__(self, records: Records, clock: Callable[[], float]) -> None:
        self._records = records
        self._clock = clock

    def collect(self) -> Iterable[Metric]:
        servers = GaugeMetricFamily(
            "ninelives_servers", "Servers right now", labels=["pool", "state"]
        )
        counts = self._records.server_counts()
        for pool in Pool:
            for state in STATES:
                servers.add_metric([pool, state], counts.get((pool, state), 0))
        yield servers

        with_notice, without = self._records.interruptions()
        lost = CounterMetricFamily(
            "ninelives_interruptions", "Servers that were taken away", labels=["notice"]
        )
        lost.add_metric(["yes"], with_notice)
        lost.add_metric(["no"], without)
        yield lost

        yield _histogram(
            "ninelives_drain_seconds",
            "From the notice until the server was empty",
            self._records.drain_seconds(),
        )
        yield _histogram(
            "ninelives_replacement_seconds",
            "From the notice, or the sudden loss, until the new server was ready",
            self._records.replacement_seconds(),
        )
        yield CounterMetricFamily(
            "ninelives_forced_pods",
            "Pods stopped by force before a deadline",
            value=self._records.forced_pods(),
        )

        cost = self._records.cost(self._clock())
        money = CounterMetricFamily("ninelives_cost_usd", "Cost of the servers", labels=["kind"])
        money.add_metric(["actual"], cost.actual / 1_000_000)
        money.add_metric(["all_on_demand"], cost.all_on_demand / 1_000_000)
        yield money


def _histogram(name: str, help_text: str, seconds: list[float]) -> HistogramMetricFamily:
    buckets = [(str(float(top)), float(sum(s <= top for s in seconds))) for top in BUCKETS]
    buckets.append(("+Inf", float(len(seconds))))
    return HistogramMetricFamily(name, help_text, buckets=buckets, sum_value=sum(seconds))
