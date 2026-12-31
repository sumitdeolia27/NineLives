import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from ninelives import cli
from ninelives.clouds import Cloud, CloudError, Pool, SpotUnavailable
from ninelives.clouds.local import LocalCloud
from ninelives.fakecloud.api import create_app
from ninelives.fakecloud.machines import CONTROL_PLANE
from tests.test_fakecloud import Lab

TOKEN = "test-token"


@pytest.fixture
def lab() -> Lab:
    return Lab()


@pytest.fixture
def app(lab: Lab) -> FastAPI:
    return create_app(lab.cloud, TOKEN, on_stop=lab.cloud.stop)


@pytest.fixture
def cloud(app: FastAPI) -> LocalCloud:
    return LocalCloud(TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}))


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_every_request_needs_the_token(app: FastAPI, lab: Lab, headers: dict[str, str]) -> None:
    client = TestClient(app, headers=headers)
    calls = [(m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods or ()]
    assert len(calls) == 12
    for method, path in calls:
        response = client.request(method, path.replace("{server_id}", "spot-0"))
        assert response.status_code == 401, (method, path)
    assert "spot-0" in lab.machines.running
    assert client.get("/docs").status_code == 404


def test_the_shared_interface_over_http(cloud: LocalCloud, lab: Lab) -> None:
    shared: Cloud = cloud
    assert len(shared.list_servers()) == 4
    new = shared.create_server(Pool.ON_DEMAND)
    assert [server.id for server in shared.list_servers() if server.pending] == [new]
    lab.finish_jobs()
    shared.destroy_server(new)
    assert len(shared.list_servers()) == 4
    notice = cloud.kill("spot-0")
    assert shared.read_notices() == [notice]


def test_errors_keep_their_meaning_over_http(cloud: LocalCloud, lab: Lab) -> None:
    with pytest.raises(CloudError, match="On-Demand"):
        cloud.kill(CONTROL_PLANE)
    lab.cloud.spot_on = False
    with pytest.raises(SpotUnavailable):
        cloud.create_server(Pool.SPOT)


def test_market_and_prices(app: FastAPI, lab: Lab) -> None:
    client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    assert client.get("/prices").json() == {"on-demand": 22400, "spot": 8100}
    assert client.put("/market", json={"spot": False}).json() == {"spot": False}
    assert lab.cloud.spot_on is False


def test_kill_command_says_what_happened(cloud: LocalCloud) -> None:
    assert "dies in 120 seconds" in cli.kill(cloud, "spot-0", notice=True)
    assert "without a notice" in cli.kill(cloud, "spot-1", notice=False)
    assert cloud.kills() == 2


def test_a_kill_can_bring_its_own_notice_time(cloud: LocalCloud) -> None:
    short, normal = cloud.kill("spot-0", notice_seconds=30), cloud.kill("spot-1")
    assert short is not None and short.deadline - short.sent_at == 30
    assert normal is not None and normal.deadline - normal.sent_at == 120
