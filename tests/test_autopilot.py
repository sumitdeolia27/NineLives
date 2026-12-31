import json
from typing import Any

import httpx2
import pytest

from ninelives.autopilot.kube import Kube, KubeError
from ninelives.autopilot.loop import Autopilot
from ninelives.autopilot.planner import Market, Node, Pod
from ninelives.clouds import Pool
from ninelives.config import Settings
from ninelives.fakecloud.machines import CONTROL_PLANE
from ninelives.records import Records
from tests.test_fakecloud import Lab

READY = {"conditions": [{"type": "Ready", "status": "True"}]}


class Api:
    """Answers like Kubernetes, and remembers what was asked."""

    def __init__(self) -> None:
        self.changes: list[str] = []
        self.eviction_status = 201
        self.down = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if self.down:
            return httpx2.Response(500, text="down")
        if request.method != "GET":
            self.changes.append(f"{request.method} {request.url.raw_path.decode()}")
            status = self.eviction_status if "eviction" in request.url.path else 200
            return httpx2.Response(status, json={})
        if request.url.path == "/api/v1/nodes":
            names = [CONTROL_PLANE, "spot-0", "spot-1", "spot-2"]
            items: list[dict[str, Any]] = [
                {"metadata": {"name": n, "labels": {}}, "spec": {}, "status": READY} for n in names
            ]
            items[0]["metadata"]["labels"]["node-role.kubernetes.io/control-plane"] = "true"
        else:
            meta = {"name": "p", "labels": {"app": "app"}}
            leaving = {"name": "q", "deletionTimestamp": "x", "deletionGracePeriodSeconds": 20}
            items = [
                {"metadata": meta, "spec": {"nodeName": "spot-0"}, "status": READY},
                {"metadata": leaving, "spec": {}, "status": {}},
                {"metadata": {"name": "r"}, "spec": {}, "status": {"phase": "Succeeded"}},
            ]
        return httpx2.Response(200, content=json.dumps({"items": items}))


@pytest.fixture
def api() -> Api:
    return Api()


@pytest.fixture
def kube(api: Api) -> Kube:
    client = httpx2.Client(base_url="http://kube", transport=httpx2.MockTransport(api))
    return Kube(client, "default")


def test_reading_nodes_and_pods(kube: Kube) -> None:
    assert kube.nodes()[1] == Node("spot-0", ready=True, blocked=False)
    assert kube.pods() == [
        Pod("p", "spot-0", app=True, ready=True),
        Pod("q", None, app=False, ready=False, stopping_grace=20),
    ]


def test_a_refused_eviction_is_not_an_error(kube: Kube, api: Api) -> None:
    assert kube.evict("p") is True
    api.eviction_status = 429
    assert kube.evict("p") is False
    api.eviction_status = 500
    with pytest.raises(KubeError):
        kube.evict("p")


def test_one_pass_from_notice_to_actions(kube: Kube, api: Api) -> None:
    lab = Lab()
    lab.cloud.auto_replace = False
    autopilot = Autopilot(kube, lab.cloud, Settings(), lambda: lab.now, Records(":memory:"))
    lab.cloud.kill("spot-0")
    autopilot.run_once()
    assert api.changes == [
        f"PATCH /api/v1/nodes/{CONTROL_PLANE}",  # Spot is available since now.
        "PATCH /api/v1/nodes/spot-0",
        "POST /api/v1/namespaces/default/pods/p/eviction",
    ]
    assert len(lab.jobs) == 1
    # A second autopilot, as after a restart, orders nothing more.
    Autopilot(kube, lab.cloud, Settings(), lambda: lab.now, Records(":memory:")).run_once()
    assert len(lab.jobs) == 1


def test_nothing_happens_when_kubernetes_cannot_be_seen(kube: Kube, api: Api) -> None:
    lab = Lab()
    lab.cloud.kill("spot-0")
    api.down = True
    Autopilot(kube, lab.cloud, Settings(), lambda: lab.now, Records(":memory:")).run_once()
    assert api.changes == []
    assert not lab.jobs


def test_the_cloud_leaves_replacing_to_the_autopilot() -> None:
    lab = Lab()
    lab.cloud.auto_replace = False
    lab.cloud.kill("spot-0", notice=False)
    lab.tick()
    assert not lab.jobs
    assert [s.pool for s in lab.cloud.list_servers()].count(Pool.SPOT) == 2


def test_the_market_note_can_be_written_and_read_back() -> None:
    note: dict[str, str] = {}

    def answer(request: httpx2.Request) -> httpx2.Response:
        if request.method == "PATCH":
            note.update(json.loads(request.content)["metadata"]["annotations"])
        items = [{"metadata": {"name": CONTROL_PLANE, "annotations": note}}]
        return httpx2.Response(200, json={"items": items})

    client = httpx2.Client(base_url="http://kube", transport=httpx2.MockTransport(answer))
    kube = Kube(client, "default")
    assert kube.read_market() is None
    for market in (Market(False, 1000.25), Market(True, 2000.5)):
        kube.write_market(CONTROL_PLANE, market)
        assert kube.read_market() == market
