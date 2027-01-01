"""What the fake cloud does. Time and machines are passed in, so tests need no cluster."""

import logging
import secrets
import threading
from collections.abc import Callable

from ninelives.clouds import CloudError, Notice, Pool, Server, SpotUnavailable
from ninelives.config import Settings
from ninelives.fakecloud.machines import CONTROL_PLANE, Machines

log = logging.getLogger(__name__)

MAX_SERVERS = 6
RETRY_SECONDS = 5
# Millionths of a dollar per hour: t3.small in Mumbai, December 2026.
PRICES = {Pool.ON_DEMAND: 22_400, Pool.SPOT: 8_100}


class UnknownServer(CloudError):
    pass


class NotAllowed(CloudError):
    pass


def in_background(job: Callable[[], None]) -> None:
    threading.Thread(target=job).start()


class FakeCloud:
    def __init__(
        self,
        machines: Machines,
        settings: Settings,
        clock: Callable[[], float],
        run: Callable[[Callable[[], None]], None] = in_background,
    ) -> None:
        self._machines = machines
        self._settings = settings
        self._clock = clock
        self._run = run
        self._lock = threading.RLock()
        self._pending: dict[str, Pool] = {}
        self._notices: dict[str, Notice] = {}
        self._retry_at = 0.0
        self._stopping = False
        self.spot_on = True
        self.kills = 0
        self.auto_replace = True  # Off while the autopilot does this job.

    def list_servers(self) -> list[Server]:
        with self._lock:
            running = self._machines.list()
            ready = [Server(n, pool) for n, pool in running.items() if n not in self._pending]
            return ready + [Server(n, pool, pending=True) for n, pool in self._pending.items()]

    def read_notices(self) -> list[Notice]:
        with self._lock:
            return list(self._notices.values())

    def spot_available(self) -> bool:
        return self.spot_on

    def prices(self) -> dict[Pool, int]:
        return PRICES

    def create_server(self, pool: Pool) -> str:
        with self._lock:
            if self._stopping:
                raise CloudError("The fake cloud is stopping")
            if pool is Pool.SPOT and not self.spot_on:
                raise SpotUnavailable("Spot has run out")
            if len(self.list_servers()) >= MAX_SERVERS:
                raise NotAllowed(f"The lab never has more than {MAX_SERVERS} servers")
            name = f"k3d-{pool}-{secrets.token_hex(3)}-0"
            self._pending[name] = pool
        log.info("ordered %s", name)
        self._run(lambda: self._create(name, pool))
        return name

    def destroy_server(self, server_id: str) -> None:
        with self._lock:
            server = self._find(server_id)
            if server.id == CONTROL_PLANE:
                raise NotAllowed(f"{server_id} runs the control plane and is never destroyed")
            self._machines.destroy(server_id)
            self._notices.pop(server_id, None)
        log.info("destroyed %s", server_id)

    def kill(
        self, server_id: str, notice: bool = True, notice_seconds: int | None = None
    ) -> Notice | None:
        """Take a Spot server back: after a notice, or at once without one."""
        seconds = self._settings.notice_seconds if notice_seconds is None else notice_seconds
        with self._lock:
            if self._find(server_id).pool is not Pool.SPOT:
                raise NotAllowed(f"{server_id} is On-Demand. Only Spot servers can be killed")
            if not notice:
                self.destroy_server(server_id)
                self.kills += 1
                return None
            if server_id in self._notices:
                raise NotAllowed(f"{server_id} already has a notice")
            now = self._clock()
            sent = Notice(server_id, now, now + seconds)
            self._notices[server_id] = sent
            self.kills += 1
        log.info("notice for %s, %d seconds", server_id, seconds)
        return sent

    def tick(self) -> None:
        """Run this often. It removes servers whose time is up and replaces dead ones."""
        with self._lock:
            for notice in list(self._notices.values()):
                if notice.deadline <= self._clock():
                    try:
                        self.destroy_server(notice.server_id)
                    except UnknownServer:  # Somebody else removed it first.
                        del self._notices[notice.server_id]
            if self.auto_replace:
                self._replace_dead_servers()

    def stop(self) -> None:
        """Order nothing more, so that the cluster can be deleted."""
        with self._lock:
            self._stopping = True

    @property
    def busy(self) -> bool:
        return bool(self._pending)

    def _replace_dead_servers(self) -> None:
        """Like a plain Auto Scaling group: it acts only after a Spot server has died."""
        servers = self.list_servers()
        spot = sum(server.pool is Pool.SPOT for server in servers)
        cluster_is_up = any(server.pool is Pool.ON_DEMAND for server in servers)
        if self._stopping or not self.spot_on or not cluster_is_up:
            return
        if self._clock() < self._retry_at:
            return
        for _ in range(self._settings.spot_servers - spot):
            self.create_server(Pool.SPOT)

    def _create(self, name: str, pool: Pool) -> None:
        try:
            self._machines.create(name, pool)
            log.info("started %s", name)
        except CloudError as error:
            log.error("could not start %s: %s", name, error)
            self._retry_at = self._clock() + RETRY_SECONDS
        finally:
            with self._lock:
                del self._pending[name]

    def _find(self, server_id: str) -> Server:
        for server in self.list_servers():
            if server.id == server_id:
                if server.pending:
                    raise NotAllowed(f"{server_id} is still starting")
                return server
        raise UnknownServer(f"There is no server called {server_id}")
