from collections.abc import Callable

import pytest

from ninelives.clouds import CloudError, Pool, Server, SpotUnavailable
from ninelives.config import Settings
from ninelives.fakecloud.__main__ import listen
from ninelives.fakecloud.cloud import MAX_SERVERS, RETRY_SECONDS, FakeCloud, NotAllowed
from ninelives.fakecloud.machines import CONTROL_PLANE


class FakeMachines:
    def __init__(self) -> None:
        self.running = {CONTROL_PLANE: Pool.ON_DEMAND, **{f"spot-{n}": Pool.SPOT for n in range(3)}}
        self.broken = False

    def list(self) -> dict[str, Pool]:
        return dict(self.running)

    def create(self, name: str, pool: Pool) -> None:
        if self.broken:
            raise CloudError("no luck")
        self.running[name] = pool

    def destroy(self, name: str) -> None:
        del self.running[name]


class Lab:
    """A fake cloud with a clock and background jobs that the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.machines = FakeMachines()
        self.jobs: list[Callable[[], None]] = []
        settings = Settings(spot_servers=3, notice_seconds=120)
        self.cloud = FakeCloud(self.machines, settings, lambda: self.now, self.jobs.append)

    def tick(self, seconds: float = 0) -> None:
        self.now += seconds
        self.cloud.tick()

    def finish_jobs(self) -> None:
        while self.jobs:
            self.jobs.pop(0)()

    def spot(self) -> list[Server]:
        return [server for server in self.cloud.list_servers() if server.pool is Pool.SPOT]


@pytest.fixture
def lab() -> Lab:
    return Lab()


def test_kill_sends_a_notice_waits_and_then_removes_the_server(lab: Lab) -> None:
    notice = lab.cloud.kill("spot-0")
    assert notice is not None
    assert notice.deadline - notice.sent_at == 120
    assert lab.cloud.read_notices() == [notice]
    lab.tick(119)
    assert "spot-0" in lab.machines.running
    lab.tick(1)
    assert "spot-0" not in lab.machines.running
    assert lab.cloud.read_notices() == []


def test_kill_without_notice_is_immediate(lab: Lab) -> None:
    assert lab.cloud.kill("spot-0", notice=False) is None
    assert "spot-0" not in lab.machines.running
    assert lab.cloud.read_notices() == []


@pytest.mark.parametrize("notice", [True, False])
def test_an_on_demand_server_cannot_be_killed(lab: Lab, notice: bool) -> None:
    lab.machines.running["extra"] = Pool.ON_DEMAND
    for server in (CONTROL_PLANE, "extra"):
        with pytest.raises(NotAllowed, match="On-Demand"):
            lab.cloud.kill(server, notice)
        lab.tick(1000)
        assert server in lab.machines.running


def test_the_control_plane_cannot_be_destroyed(lab: Lab) -> None:
    with pytest.raises(NotAllowed):
        lab.cloud.destroy_server(CONTROL_PLANE)
    assert CONTROL_PLANE in lab.machines.running


def test_unknown_and_repeated_kills_are_refused(lab: Lab) -> None:
    with pytest.raises(CloudError, match="no server"):
        lab.cloud.kill("somebody-elses-container")
    lab.cloud.kill("spot-0")
    with pytest.raises(NotAllowed, match="already"):
        lab.cloud.kill("spot-0")


def test_a_server_is_replaced_only_after_it_has_died(lab: Lab) -> None:
    lab.cloud.kill("spot-0")
    lab.tick(119)
    assert not lab.jobs
    lab.tick(1)
    assert len(lab.jobs) == 1
    lab.tick(1)  # The replacement is still on its way. Do not order another.
    assert len(lab.jobs) == 1
    assert [server.pending for server in lab.spot()] == [False, False, True]
    lab.finish_jobs()
    assert [server.pending for server in lab.spot()] == [False, False, False]


def test_two_servers_can_die_at_once(lab: Lab) -> None:
    lab.cloud.kill("spot-0")
    lab.cloud.kill("spot-1")
    lab.tick(120)
    lab.finish_jobs()
    names = {server.id for server in lab.spot()}
    assert len(names) == 3
    assert not names & {"spot-0", "spot-1"}


def test_no_spot_server_while_spot_has_run_out(lab: Lab) -> None:
    lab.cloud.spot_on = False
    with pytest.raises(SpotUnavailable):
        lab.cloud.create_server(Pool.SPOT)
    lab.cloud.kill("spot-0", notice=False)
    lab.tick()
    assert not lab.jobs
    lab.cloud.create_server(Pool.ON_DEMAND)
    lab.cloud.spot_on = True
    lab.tick()
    assert len(lab.jobs) == 2


def test_a_failed_start_is_tried_again_later(lab: Lab) -> None:
    lab.machines.broken = True
    lab.cloud.kill("spot-0", notice=False)
    lab.tick()
    lab.finish_jobs()
    assert len(lab.spot()) == 2
    lab.tick()
    assert not lab.jobs
    lab.machines.broken = False
    lab.tick(RETRY_SECONDS)
    lab.finish_jobs()
    assert len(lab.spot()) == 3


def test_the_lab_has_a_size_limit(lab: Lab) -> None:
    for _ in range(MAX_SERVERS - 4):
        lab.cloud.create_server(Pool.SPOT)
    with pytest.raises(NotAllowed, match="more than"):
        lab.cloud.create_server(Pool.SPOT)


def test_nothing_is_ordered_while_stopping_or_without_a_cluster(lab: Lab) -> None:
    lab.cloud.stop()
    lab.cloud.kill("spot-0", notice=False)
    lab.tick()
    assert not lab.jobs
    empty = Lab()
    empty.machines.running.clear()
    empty.tick()
    assert not empty.jobs


def test_it_listens_only_here_and_for_the_cluster() -> None:
    # 192.0.2.1 is never an address of this machine, like the cluster's one on Docker Desktop.
    for cluster_ip, expected in [
        ("127.0.0.2", ["127.0.0.1", "127.0.0.2"]),
        ("192.0.2.1", ["127.0.0.1"]),
        (None, ["127.0.0.1"]),
    ]:
        sockets = listen(cluster_ip, port=0)
        assert [one.getsockname()[0] for one in sockets] == expected
        for one in sockets:
            one.close()
