from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ninelives.clouds import CloudError, Pool
from ninelives.clouds.local import LocalCloud
from ninelives.dashboard.api import create_app
from ninelives.dashboard.charts import ChartReader
from ninelives.dashboard.watch import Watcher
from ninelives.fakecloud import api as cloud_api
from ninelives.fakecloud.machines import CONTROL_PLANE
from tests.test_fakecloud import Lab

TOKEN = {"X-NineLives-Token": "page-token"}
BOARD = Path("deploy/monitoring/board.json")
HOME = "http://127.0.0.1:8070"


class Demo:
    """The dashboard on top of a fake cloud and a k6 that says what the test wants."""

    def __init__(self, page: Path) -> None:
        self.lab = Lab()
        self.requests: int | None = None  # None: k6 is not running.
        self.failed = 0
        self.switched: list[bool] = []
        client = TestClient(
            cloud_api.create_app(self.lab.cloud, "t", on_stop=self.lab.cloud.stop),
            headers={"Authorization": "Bearer t"},
        )
        self.cloud = LocalCloud(client)
        k6 = httpx2.Client(base_url="http://k6", transport=httpx2.MockTransport(self._k6))
        self.pods: dict[str, int] | None = None
        self.watcher = Watcher(self.cloud, k6, lambda: self.pods, lambda: self.lab.now)
        self.prometheus_up = True
        prometheus = httpx2.Client(
            base_url="http://prometheus", transport=httpx2.MockTransport(self._prometheus)
        )
        charts = ChartReader(prometheus, BOARD, lambda: self.lab.now)
        self.app: FastAPI = create_app(
            self.watcher, charts.read, self.cloud.kill, self.switched.append, "page-token", page
        )
        self.browser = TestClient(self.app, base_url=HOME)

    def _k6(self, request: httpx2.Request) -> httpx2.Response:
        if self.requests is None:
            raise httpx2.ConnectError("refused", request=request)
        counts = {"http_reqs": self.requests, "failed_requests": self.failed}
        data = [{"id": k, "attributes": {"sample": {"count": v}}} for k, v in counts.items()]
        return httpx2.Response(200, json={"data": data})

    def _prometheus(self, request: httpx2.Request) -> httpx2.Response:
        if not self.prometheus_up:
            raise httpx2.ConnectError("refused", request=request)
        start = int(request.url.params["start"])
        values = [[start, "3"], [start + 10, "NaN"], [start + 15, "4.5"]]
        result = [] if "starting" in request.url.params["query"] else [{"values": values}]
        return httpx2.Response(200, json={"data": {"result": result}})

    def view(self) -> dict[str, Any]:
        self.watcher.look_at_pods()
        self.watcher.look()
        view: dict[str, Any] = self.browser.get("/api/view").json()
        return view


@pytest.fixture
def demo(tmp_path: Path) -> Demo:
    (tmp_path / "index.html").write_text('<meta content="__NINELIVES_TOKEN__">')
    return Demo(tmp_path)


@pytest.mark.parametrize("headers", [{}, {"X-NineLives-Token": "wrong"}])
def test_a_button_press_without_the_token_gets_403(demo: Demo, headers: dict[str, str]) -> None:
    kill = demo.browser.post("/api/kill", json={"server_id": "spot-0"}, headers=headers)
    switch = demo.browser.put("/api/autopilot", json={"on": False}, headers=headers)
    assert (kill.status_code, switch.status_code) == (403, 403)
    assert demo.cloud.kills() == 0
    assert demo.switched == []


@pytest.mark.parametrize("path", ["/", "/api/view", "/assets/x.js"])
def test_a_wrong_host_gets_400(demo: Demo, path: str) -> None:
    assert demo.browser.get(path, headers={"Host": "evil.example"}).status_code == 400


def test_the_page_holds_the_token_and_cannot_be_framed(demo: Demo) -> None:
    answer = demo.browser.get("/")
    assert "page-token" in answer.text
    assert "frame-ancestors 'none'" in answer.headers["Content-Security-Policy"]
    assert "Access-Control-Allow-Origin" not in answer.headers


def test_a_kill_is_on_the_page_at_once(demo: Demo) -> None:
    assert demo.view()["killed"] == 0
    answer = demo.browser.post("/api/kill", json={"server_id": "spot-0"}, headers=TOKEN)
    assert answer.status_code == 200
    view = answer.json()
    assert view == demo.browser.get("/api/view").json()  # Without another look.
    assert view["killed"] == 1
    rows = {row["id"]: row for row in view["servers"]}
    assert rows["spot-0"]["status"] == "leaving"
    assert (rows["spot-0"]["seconds_left"], rows["spot-0"]["notice_seconds"]) == (120, 120)
    assert rows["spot-1"]["status"] == "running"


def test_on_demand_is_refused_with_the_reason(demo: Demo) -> None:
    answer = demo.browser.post("/api/kill", json={"server_id": CONTROL_PLANE}, headers=TOKEN)
    assert answer.status_code == 409
    assert "On-Demand" in answer.json()["detail"]


def test_the_switch(demo: Demo) -> None:
    answer = demo.browser.put("/api/autopilot", json={"on": False}, headers=TOKEN)
    assert answer.status_code == 200
    assert demo.switched == [False]
    demo.cloud.set_auto_replace(True)
    assert demo.view()["autopilot"] is False


def test_failures_are_the_count_of_k6_and_stay_after_it_stops(demo: Demo) -> None:
    assert demo.view()["failed"] is None
    demo.requests, demo.failed = 100, 0
    demo.view()
    demo.lab.now += 2
    demo.requests, demo.failed = 200, 7
    view = demo.view()
    assert (view["failed"], view["requests"], view["traffic"]) == (7, 200, 50)
    demo.requests = None
    view = demo.view()
    assert (view["failed"], view["traffic"]) == (7, None)


def test_money_saved(demo: Demo) -> None:
    demo.view()
    demo.lab.now += 3600
    assert f"{demo.view()['saved']:.1%}" == "47.9%"


def test_a_cloud_that_does_not_answer_is_reported(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    demo.view()

    def broken() -> None:
        raise CloudError("The fake cloud does not answer")

    monkeypatch.setattr(demo.cloud, "list_servers", broken)
    view = demo.view()
    assert "does not answer" in view["problem"]
    assert len(view["servers"]) == 4


def test_the_graphs_are_those_of_the_grafana_board(demo: Demo) -> None:
    charts = demo.browser.get("/api/charts").json()["charts"]
    assert [chart["title"] for chart in charts] == [
        "Failed requests per second",
        "Servers",
        "Average drain and replacement time",
        "Cost",
    ]
    servers = {series["label"]: series for series in charts[1]["series"]}
    assert charts[1]["stacked"] is True
    assert len(servers["Spot"]["values"]) == 181
    assert servers["Spot"]["values"][:4] == [3, None, None, 4.5]
    assert set(servers["Spot, starting"]["values"]) == {None}


def test_the_graphs_need_prometheus_but_the_rest_does_not(demo: Demo) -> None:
    demo.prometheus_up = False
    assert demo.browser.get("/api/charts").status_code == 503
    assert len(demo.view()["servers"]) == 4


def test_the_story_of_a_kill(demo: Demo) -> None:
    demo.cloud.set_auto_replace(False)
    demo.pods = {"spot-0": 2, "spot-1": 2}
    view = demo.view()
    assert view["events"] == []
    rows = {row["id"]: row for row in view["servers"]}
    assert (rows["spot-0"]["pods"], rows["spot-0"]["price"]) == (2, 8100)
    assert (rows["spot-2"]["pods"], rows[CONTROL_PLANE]["price"]) == (0, 22400)

    demo.cloud.kill("spot-0")
    new = demo.cloud.create_server(Pool.SPOT)
    demo.view()
    demo.lab.finish_jobs()
    demo.view()
    demo.pods = {"spot-1": 2, new: 2}
    demo.view()
    demo.view()  # Nothing is told twice.
    demo.cloud.destroy_server("spot-0")
    demo.cloud.kill("spot-1", notice=False)
    story = [(event["kind"], event["server"]) for event in demo.view()["events"]]
    assert story[::-1][:2] in (
        [("ordered", new), ("notice", "spot-0")],
        [("notice", "spot-0"), ("ordered", new)],
    )
    assert story[::-1][2:] == [
        ("started", new),
        ("empty", "spot-0"),
        ("gone", "spot-0"),
        ("lost", "spot-1"),
    ]


def test_switching_the_autopilot_is_part_of_the_story(demo: Demo) -> None:
    demo.cloud.set_auto_replace(False)
    demo.view()
    demo.cloud.set_auto_replace(True)
    assert [event["kind"] for event in demo.view()["events"]] == ["autopilot-off"]


def test_unknown_pods_are_not_shown_as_none_left(demo: Demo) -> None:
    demo.view()
    demo.cloud.kill("spot-0")
    demo.view()
    view = demo.view()
    assert {row["pods"] for row in view["servers"]} == {None}
    assert "empty" not in [event["kind"] for event in view["events"]]


def test_a_server_with_a_notice_never_counts_as_lost(
    demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    demo.view()
    demo.cloud.kill("spot-0")
    demo.view()
    monkeypatch.setattr(demo.cloud, "read_notices", list)  # Gone just before its server.
    rows = {row["id"]: row for row in demo.view()["servers"]}
    assert rows["spot-0"]["status"] == "leaving"
    demo.cloud.destroy_server("spot-0")
    assert demo.view()["events"][0]["kind"] == "gone"
