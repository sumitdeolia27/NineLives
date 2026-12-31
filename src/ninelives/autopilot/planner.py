"""The rules, as a pure function: what exists and the time go in, a list of actions comes out.

Nothing is remembered between passes. Everything is read again from Kubernetes and the
cloud, so an autopilot that restarts halfway simply carries on (rule 9).
How long Spot has been out or back is written on the On-Demand node, for the same reason.
"""

from dataclasses import dataclass

from ninelives.clouds import Notice, Pool, Server
from ninelives.config import Settings

# How long a pod gets to stop when time has run out. The app needs just over 5 seconds.
FORCED_GRACE_SECONDS = 7


@dataclass(frozen=True)
class Node:
    name: str  # The same as the server's id.
    ready: bool = True
    blocked: bool = False
    home: bool = False  # Runs the control plane and the autopilot. Never retired.


@dataclass(frozen=True)
class Pod:
    name: str
    node: str | None  # None until it has been given a node.
    app: bool = True  # Part of the app, so it counts when spreading.
    ready: bool = True
    stopping_grace: int | None = None  # Seconds it was given to stop, if it is stopping.


@dataclass(frozen=True)
class Market:
    """Whether Spot can be had, and since when that has been so."""

    available: bool
    since: float


@dataclass(frozen=True)
class State:
    nodes: list[Node]
    pods: list[Pod]
    notices: list[Notice]
    servers: list[Server]
    spot_available: bool = True
    market: Market | None = None  # As written down by an earlier pass.


@dataclass(frozen=True)
class BlockNode:
    node: str


@dataclass(frozen=True)
class OrderServer:
    pool: Pool


@dataclass(frozen=True)
class EvictPod:
    pod: str


@dataclass(frozen=True)
class ForcePod:
    """Time is nearly up: stop the pod, whatever the disruption budget says."""

    pod: str
    grace_seconds: int


@dataclass(frozen=True)
class ForgetPod:
    """The pod's server is already gone. Remove the record so traffic stops going there."""

    pod: str


@dataclass(frozen=True)
class RemoveNode:
    node: str


@dataclass(frozen=True)
class DestroyServer:
    """Give back an On-Demand server that is empty and no longer needed."""

    server: str


@dataclass(frozen=True)
class WriteMarket:
    node: str
    market: Market


Action = (
    WriteMarket
    | DestroyServer
    | BlockNode
    | OrderServer
    | EvictPod
    | ForcePod
    | ForgetPod
    | RemoveNode
)


def plan(state: State, now: float, settings: Settings) -> list[Action]:
    if not any(server.pool is Pool.ON_DEMAND for server in state.servers):
        # The autopilot runs on an On-Demand server, so this list cannot be right.
        return []
    market = state.market
    news: list[Action] = []
    if market is None or market.available != state.spot_available:
        market = Market(state.spot_available, now)
        news = [WriteMarket(node.name, market) for node in state.nodes if node.home]
    return [
        *news,
        *_clean_up(state),
        *_block(state),
        *_order(state, market, now, settings),
        *_empty(state, now, settings),
        *_retire(state),
        *(_return_to_spot(state, market, now, settings) or _spread(state)),
    ]


def _clean_up(state: State) -> list[Action]:
    """Rule 8. It comes first: until a dead server is removed, requests still go to it."""
    alive = {server.id for server in state.servers}
    dead = [node.name for node in state.nodes if node.name not in alive]
    pods = [ForgetPod(pod.name) for pod in state.pods if pod.node and pod.node not in alive]
    return [*pods, *(RemoveNode(name) for name in dead)]


def _block(state: State) -> list[Action]:
    """Rule 1, first half."""
    noticed = _noticed(state)
    return [BlockNode(n.name) for n in _alive(state) if n.name in noticed and not n.blocked]


def _order(state: State, market: Market, now: float, settings: Settings) -> list[Action]:
    """Rules 1, 4 and 6. A server that is leaving no longer counts, so its replacement is due now.

    Servers that are still starting do count, so nothing is ordered twice.
    """
    spot, on_demand = _staying(state)
    floor: list[Action] = [OrderServer(Pool.ON_DEMAND)] * (settings.on_demand_floor - on_demand)
    # On-Demand servers above the floor are standing in for Spot servers.
    stand_ins = max(0, on_demand - settings.on_demand_floor)
    missing = settings.spot_servers - spot - stand_ins
    if market.available:
        return floor + [OrderServer(Pool.SPOT)] * missing
    if now - market.since >= settings.spot_wait_seconds:
        return floor + [OrderServer(Pool.ON_DEMAND)] * missing
    return floor


def _empty(state: State, now: float, settings: Settings) -> list[Action]:
    """Rules 2 and 3: ask politely, then force what is left just before the deadline."""
    actions: list[Action] = []
    alive = {server.id for server in state.servers}
    for notice in state.notices:
        if notice.server_id not in alive:
            continue
        last_moment = now >= notice.deadline - settings.force_before_seconds
        for pod in state.pods:
            if pod.node != notice.server_id:
                continue
            if last_moment:
                if pod.stopping_grace is None:
                    actions.append(ForcePod(pod.name, FORCED_GRACE_SECONDS))
                elif pod.stopping_grace > FORCED_GRACE_SECONDS:
                    # Kubernetes does not really hurry a pod that is already stopping.
                    # Only 0 removes it at once.
                    actions.append(ForcePod(pod.name, 0))
            elif pod.stopping_grace is None:
                actions.append(ForcePod(pod.name, 30))
    return actions


def _retire(state: State) -> list[Action]:
    """Rule 5, last step: empty the blocked stand-in politely, then give it back."""
    actions: list[Action] = []
    for name in _retiring(state):
        pods = [pod for pod in state.pods if pod.node == name]
        if not pods:
            actions.append(DestroyServer(name))
        actions += [EvictPod(pod.name) for pod in pods if pod.stopping_grace is None]
    return actions


def _return_to_spot(state: State, market: Market, now: float, settings: Settings) -> list[Action]:
    """Rule 5: one server at a time. The new Spot server comes first, then a stand-in goes."""
    spot, on_demand = _staying(state)
    stand_ins = on_demand - settings.on_demand_floor
    everything_runs = {node.name for node in _usable(state)} == {s.id for s in state.servers}
    if stand_ins <= 0 or not everything_runs or not _calm(state):
        return []
    if spot + stand_ins > settings.spot_servers:
        homes = {node.name for node in state.nodes if node.home}
        candidates = [s.id for s in state.servers if s.pool is Pool.ON_DEMAND and s.id not in homes]
        return [BlockNode(min(candidates))] if candidates else []
    if market.available and now - market.since >= settings.spot_return_seconds:
        return [OrderServer(Pool.SPOT)]
    return []


def _spread(state: State) -> list[Action]:
    """Rule 7: one pod at a time, only while everything is calm.

    The app's own spread rule makes Kubernetes put the moved pod on the emptiest server.
    """
    if not _calm(state):
        return []
    app = [pod for pod in state.pods if pod.app]
    names = sorted(node.name for node in _usable(state))
    count = {name: sum(pod.node == name for pod in app) for name in names}
    fullest = max(count, key=lambda name: count[name])
    if count[fullest] - min(count.values()) <= 1:
        return []
    return [EvictPod(min(pod.name for pod in app if pod.node == fullest))]


def _noticed(state: State) -> set[str]:
    return {notice.server_id for notice in state.notices}


def _alive(state: State) -> list[Node]:
    ids = {server.id for server in state.servers}
    return [node for node in state.nodes if node.name in ids]


def _usable(state: State) -> list[Node]:
    return [node for node in _alive(state) if node.ready and not node.blocked]


def _retiring(state: State) -> list[str]:
    """A blocked On-Demand server is one that rule 5 is giving back."""
    pools = {server.id: server.pool for server in state.servers}
    return [
        node.name
        for node in _alive(state)
        if node.blocked and not node.home and pools[node.name] is Pool.ON_DEMAND
    ]


def _staying(state: State) -> tuple[int, int]:
    """How many Spot and On-Demand servers are not on their way out."""
    leaving = _noticed(state) | set(_retiring(state))
    pools = [server.pool for server in state.servers if server.id not in leaving]
    return pools.count(Pool.SPOT), pools.count(Pool.ON_DEMAND)


def _calm(state: State) -> bool:
    """No open notice, and every app pod is ready on a server that stays."""
    usable = {node.name for node in _usable(state)}
    return (
        bool(usable)
        and not state.notices
        and all(
            pod.ready and pod.stopping_grace is None and pod.node in usable
            for pod in state.pods
            if pod.app
        )
    )
