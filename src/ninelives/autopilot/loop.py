"""Once a second: look, plan, act."""

import logging
import sqlite3
from collections.abc import Callable

from ninelives.autopilot.kube import Kube, KubeError
from ninelives.autopilot.planner import (
    Action,
    BlockNode,
    DestroyServer,
    EvictPod,
    ForcePod,
    ForgetPod,
    OrderServer,
    RemoveNode,
    State,
    WriteMarket,
    plan,
)
from ninelives.clouds import Cloud, CloudError
from ninelives.config import Settings
from ninelives.records import Records

log = logging.getLogger(__name__)


class Autopilot:
    def __init__(
        self,
        kube: Kube,
        cloud: Cloud,
        settings: Settings,
        clock: Callable[[], float],
        records: Records,
    ) -> None:
        self._records = records
        self._kube = kube
        self._cloud = cloud
        self._settings = settings
        self._clock = clock

    def run_once(self) -> None:
        try:
            # Nodes before servers: a node that joins in between then has its server listed,
            # and is not mistaken for a dead one.
            nodes, pods, market = self._kube.nodes(), self._kube.pods(), self._kube.read_market()
            notices, servers = self._cloud.read_notices(), self._cloud.list_servers()
            spot_available, prices = self._cloud.spot_available(), self._cloud.prices()
        except (KubeError, CloudError) as error:
            log.error("cannot see everything, so nothing is changed: %s", error)
            return
        now = self._clock()
        ready = {node.name for node in nodes if node.ready}
        homes = {pod.name: pod.node for pod in pods if pod.node}
        busy = set(homes.values())
        self._record(lambda: self._records.saw(now, servers, ready, notices, busy, prices))
        state = State(nodes, pods, notices, servers, spot_available, market)
        for action in plan(state, now, self._settings):
            try:
                self._do(action, homes)
            except (KubeError, CloudError) as error:
                log.error("%s failed: %s", action, error)

    def _record(self, write: Callable[[], None]) -> None:
        try:
            write()
        except sqlite3.Error as error:  # Saving servers matters more than the books.
            log.error("could not write a record: %s", error)

    def _do(self, action: Action, homes: dict[str, str]) -> None:
        match action:
            case BlockNode(node):
                self._kube.block(node)
            case OrderServer(pool):
                new = self._cloud.create_server(pool)
                log.info("ordered %s", new)
                self._record(lambda: self._records.ordered(new))
            case DestroyServer(server):
                # Written first, so that it is not taken for a sudden loss.
                self._record(lambda: self._records.gone(server, self._clock()))
                self._cloud.destroy_server(server)
            case WriteMarket(node, market):
                self._kube.write_market(node, market)
            case EvictPod(pod):
                if not self._kube.evict(pod):
                    return  # The budget is used up. Ask again in the next pass.
            case ForcePod(pod, grace_seconds):
                self._kube.delete_pod(pod, grace_seconds)
                self._record(lambda: self._records.forced(homes[pod]))
            case ForgetPod(pod):
                self._kube.delete_pod(pod, 0)
            case RemoveNode(node):
                self._kube.remove_node(node)
        log.info("%s", action)
