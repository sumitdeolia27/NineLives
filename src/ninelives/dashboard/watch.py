"""What the dashboard shows. It looks at the fake cloud and at k6 a few times a second."""

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace

import httpx2

from ninelives.clouds import CloudError, Notice, Pool
from ninelives.clouds.local import LocalCloud
from ninelives.records import Records

RATE_SECONDS = 10
EVENTS_KEPT = 30


@dataclass(frozen=True)
class Row:
    id: str
    pool: Pool
    status: str  # running, starting or leaving
    price: int  # Millionths of a dollar per hour.
    pods: int | None  # Pods of the app. None if Kubernetes does not answer.
    seconds_left: float | None = None
    notice_seconds: float | None = None  # How long the whole notice is.


@dataclass(frozen=True)
class Event:
    at: float
    # ordered, started, notice, empty, gone, lost, returned, autopilot-on or autopilot-off
    kind: str
    server: str | None = None


@dataclass(frozen=True)
class View:
    servers: list[Row] = field(default_factory=list)
    killed: int = 0  # Since the dashboard started, like the money.
    failed: int | None = None  # k6's own count. None until k6 has been seen.
    saved: float | None = None  # From 0 to 1.
    requests: int | None = None  # All requests of this k6 run.
    traffic: int | None = None  # Requests per second. None if k6 does not answer.
    autopilot: bool = True
    events: list[Event] = field(default_factory=list)  # The newest first.
    problem: str | None = None


class Watcher:
    def __init__(
        self,
        cloud: LocalCloud,
        k6: httpx2.Client,
        count_pods: Callable[[], dict[str, int] | None],
        clock: Callable[[], float],
    ) -> None:
        self._cloud = cloud
        self._k6 = k6
        self._count_pods = count_pods
        self._clock = clock
        self._lock = threading.Lock()
        self._records = Records(":memory:")
        self._kills_before = cloud.kills()
        self._pods: dict[str, int] | None = None  # By server.
        self._emptied: set[str] = set()
        self._notices: dict[str, Notice] = {}
        self._requests: deque[tuple[float, int]] = deque()
        self.view = View()

    def look_at_pods(self) -> None:
        """Slower than the rest, so it has its own thread."""
        self._pods = self._count_pods()

    def look(self) -> None:
        with self._lock:
            self._look_at_traffic()
            try:
                self._look_at_cloud()
            except CloudError as error:
                self.view = replace(self.view, problem=str(error))

    def _look_at_cloud(self) -> None:
        servers, prices = self._cloud.list_servers(), self._cloud.prices()
        # The notice goes away a moment before its server does, so it is remembered until then.
        self._notices |= {notice.server_id: notice for notice in self._cloud.read_notices()}
        ids = {server.id for server in servers}
        notices = self._notices = {id: n for id, n in self._notices.items() if id in ids}
        now = self._clock()
        self._records.saw(now, servers, set(), [], set(), prices)
        cost = self._records.cost(now)
        rows = []
        for server in sorted(servers, key=lambda server: (server.pool, server.id)):
            status = "starting" if server.pending else "running"
            left = whole = None
            if notice := notices.get(server.id):
                status, left = "leaving", max(0.0, notice.deadline - now)
                whole = notice.deadline - notice.sent_at
            pods = None if self._pods is None else self._pods.get(server.id, 0)
            rows.append(Row(server.id, server.pool, status, prices[server.pool], pods, left, whole))
        autopilot = not self._cloud.auto_replace()
        events = self._news(now, rows, autopilot) + self.view.events
        self.view = replace(
            self.view,
            servers=rows,
            killed=self._cloud.kills() - self._kills_before,
            saved=cost.saved if cost.all_on_demand else None,
            autopilot=autopilot,
            events=events[:EVENTS_KEPT],
            problem=None,
        )

    def _news(self, now: float, rows: list[Row], autopilot: bool) -> list[Event]:
        """What changed since the last look."""
        if not self.view.servers:
            return []  # The first look. Nothing is new yet.
        before = {row.id: row for row in self.view.servers}
        after = {row.id for row in rows}
        news = []
        for row in rows:
            old = before.get(row.id)
            if old is None:
                news.append(Event(now, "ordered", row.id))
            if row.status == "running" and (old is None or old.status == "starting"):
                news.append(Event(now, "started", row.id))
            if row.status == "leaving" and (old is None or old.status != "leaving"):
                news.append(Event(now, "notice", row.id))
            elif row.status == "leaving" and row.pods == 0 and row.id not in self._emptied:
                self._emptied.add(row.id)
                news.append(Event(now, "empty", row.id))
        for row in self.view.servers:
            if row.id not in after:
                spot = "gone" if row.status == "leaving" else "lost"
                news.append(Event(now, spot if row.pool is Pool.SPOT else "returned", row.id))
        if autopilot != self.view.autopilot:
            news.append(Event(now, "autopilot-on" if autopilot else "autopilot-off"))
        return news[::-1]

    def _look_at_traffic(self) -> None:
        try:
            answer = self._k6.get("/v1/metrics")
        except httpx2.TransportError:
            # k6 has stopped. Its last count stays on the page.
            self._requests.clear()
            self.view = replace(self.view, traffic=None)
            return
        samples = {m["id"]: m["attributes"]["sample"] for m in answer.json()["data"]}
        if "failed_requests" not in samples or "http_reqs" not in samples:
            return  # k6 has only just started.
        failed = int(samples["failed_requests"]["count"])
        self.view = replace(
            self.view,
            failed=failed,
            requests=int(samples["http_reqs"]["count"]),
            traffic=self._rate(samples["http_reqs"]),
        )

    def _rate(self, sample: dict[str, float]) -> int | None:
        now, count = self._clock(), int(sample["count"])
        seen = self._requests
        if seen and count < seen[-1][1]:  # A new k6 run.
            seen.clear()
        seen.append((now, count))
        while now - seen[0][0] > RATE_SECONDS:
            seen.popleft()
        first, before = seen[0]
        return round((count - before) / (now - first)) if now - first >= 1 else self.view.traffic
