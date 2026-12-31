"""One test or more for each rule in the specification. No cluster, and a made-up time."""

from dataclasses import replace

from ninelives.autopilot.planner import (
    FORCED_GRACE_SECONDS,
    Action,
    BlockNode,
    DestroyServer,
    EvictPod,
    ForcePod,
    ForgetPod,
    Market,
    Node,
    OrderServer,
    Pod,
    RemoveNode,
    State,
    WriteMarket,
    plan,
)
from ninelives.clouds import Notice, Pool, Server
from ninelives.config import Settings

HOME = "on-demand-0"
NAMES = [HOME, "spot-0", "spot-1", "spot-2"]
NOW = 1000.0
SETTINGS = Settings()


def calm() -> State:
    """1 On-Demand and 3 Spot servers with 2 pods each: a-<server> and b-<server>."""
    return State(
        nodes=[Node(name, home=name == HOME) for name in NAMES],
        pods=[Pod(f"{letter}-{name}", name) for name in NAMES for letter in "ab"],
        notices=[],
        servers=[Server(name, Pool.ON_DEMAND if name == HOME else Pool.SPOT) for name in NAMES],
        market=Market(True, 0),
    )


def noticed(state: State, *names: str, seconds_left: float = 120) -> State:
    return replace(state, notices=[Notice(n, NOW, NOW + seconds_left) for n in names])


def blocked(state: State, *names: str) -> State:
    return replace(state, nodes=[replace(n, blocked=n.name in names) for n in state.nodes])


def without_server(state: State, name: str) -> State:
    return replace(state, servers=[s for s in state.servers if s.id != name])


def with_server(state: State, name: str, pending: bool = False) -> State:
    return replace(state, servers=[*state.servers, Server(name, Pool.SPOT, pending)])


def act(state: State) -> list[Action]:
    return plan(state, NOW, SETTINGS)


def test_nothing_to_do() -> None:
    assert act(calm()) == []


def test_rule_1_a_notice_blocks_the_server_and_orders_another_in_the_same_pass() -> None:
    actions = act(noticed(calm(), "spot-0"))
    assert actions[:2] == [BlockNode("spot-0"), OrderServer(Pool.SPOT)]


def test_rule_1_a_server_that_is_still_starting_is_not_ordered_again() -> None:
    state = with_server(blocked(noticed(calm(), "spot-0"), "spot-0"), "new", pending=True)
    assert not [a for a in act(state) if isinstance(a, OrderServer | BlockNode)]


def test_rule_1_two_notices_at_once() -> None:
    actions = act(noticed(calm(), "spot-0", "spot-1"))
    assert actions.count(OrderServer(Pool.SPOT)) == 2
    assert {BlockNode("spot-0"), BlockNode("spot-1")} <= set(actions)
    assert len([a for a in actions if isinstance(a, EvictPod)]) == 4


def test_rule_2_pods_are_evicted_not_deleted() -> None:
    actions = act(noticed(calm(), "spot-0", seconds_left=11))
    assert actions[2:] == [EvictPod("a-spot-0"), EvictPod("b-spot-0")]


def test_rule_2_a_pod_that_is_already_leaving_is_left_alone() -> None:
    state = noticed(calm(), "spot-0")
    pods = [replace(p, stopping_grace=20 if p.node == "spot-0" else None) for p in state.pods]
    assert not [a for a in act(replace(state, pods=pods)) if isinstance(a, EvictPod | ForcePod)]


def test_rule_3_what_is_left_10_seconds_before_the_end_is_forced_once() -> None:
    state = noticed(calm(), "spot-0", seconds_left=10)
    grace = FORCED_GRACE_SECONDS
    assert act(state)[2:] == [ForcePod("a-spot-0", grace), ForcePod("b-spot-0", grace)]
    stuck = [replace(p, stopping_grace=600) for p in state.pods]
    assert act(replace(state, pods=stuck))[2:] == [ForcePod("a-spot-0", 0), ForcePod("b-spot-0", 0)]
    forced = [replace(p, stopping_grace=FORCED_GRACE_SECONDS) for p in state.pods]
    assert act(replace(state, pods=forced))[2:] == []


def test_rule_6_an_on_demand_server_always_runs() -> None:
    more = Settings(on_demand_floor=2)
    assert plan(calm(), NOW, more) == [OrderServer(Pool.ON_DEMAND)]


def test_rule_7_one_pod_moves_to_a_new_empty_server() -> None:
    state = with_server(without_server(calm(), "spot-0"), "new")
    nodes = [Node(name, home=name == HOME) for name in (HOME, "spot-1", "spot-2", "new")]
    homes = [HOME] * 3 + ["spot-1"] * 3 + ["spot-2"] * 2
    pods = [Pod(f"pod-{n}", home) for n, home in enumerate(homes)]
    state = replace(state, nodes=nodes, pods=pods)
    assert act(state) == [EvictPod("pod-0")]

    # Not while a pod is on the move, not while a notice is open, not to a server not ready.
    assert act(replace(state, pods=[*pods[:7], replace(pods[7], ready=False)])) == []
    assert act(replace(state, pods=[*pods[:7], replace(pods[7], node=None)])) == []
    assert act(replace(state, pods=[*pods[:7], replace(pods[7], stopping_grace=20)])) == []
    assert act(replace(state, nodes=[*nodes[:3], Node("new", ready=False)])) == []
    assert EvictPod("pod-0") not in act(noticed(state, "spot-2"))


def test_rule_7_stops_when_servers_differ_by_one_pod() -> None:
    state = calm()
    assert act(replace(state, pods=state.pods[:-1])) == []


def test_rule_8_a_server_that_vanished_without_a_notice() -> None:
    assert act(without_server(calm(), "spot-0")) == [
        ForgetPod("a-spot-0"),
        ForgetPod("b-spot-0"),
        RemoveNode("spot-0"),
        OrderServer(Pool.SPOT),
    ]


def test_rule_8_a_broken_server_list_removes_nothing() -> None:
    assert act(replace(calm(), servers=[])) == []


def test_rule_9_a_restart_in_the_middle_of_a_drain() -> None:
    """The planner has no memory, so what a new autopilot sees is all it needs."""
    state = with_server(blocked(noticed(calm(), "spot-0"), "spot-0"), "new", pending=True)
    state = replace(state, pods=[p for p in state.pods if p.name != "a-spot-0"])
    assert act(state) == [EvictPod("b-spot-0")]


def market(state: State, available: bool, seconds: float) -> State:
    since = Market(available, NOW - seconds)
    return replace(state, spot_available=available, market=since)


def with_stand_in() -> State:
    """spot-0 has been replaced by an On-Demand server called stand-in."""
    state = calm()
    return replace(
        state,
        nodes=[replace(n, name="stand-in") if n.name == "spot-0" else n for n in state.nodes],
        pods=[replace(p, node="stand-in") if p.node == "spot-0" else p for p in state.pods],
        servers=[
            Server("stand-in", Pool.ON_DEMAND) if s.id == "spot-0" else s for s in state.servers
        ],
    )


def test_rule_4_wait_10_seconds_for_spot_then_order_on_demand() -> None:
    lost = without_server(replace(calm(), nodes=calm().nodes[:1], pods=[]), "spot-0")
    assert act(market(lost, False, 9.9)) == []
    assert act(market(lost, False, 10)) == [OrderServer(Pool.ON_DEMAND)]
    assert act(market(lost, True, 0)) == [OrderServer(Pool.SPOT)]


def test_rule_4_a_stand_in_counts_so_nothing_more_is_ordered() -> None:
    assert act(market(with_stand_in(), False, 1000)) == []


def test_the_first_look_and_every_change_of_the_market_is_written_down() -> None:
    assert act(replace(calm(), market=None)) == [WriteMarket(HOME, Market(True, NOW))]
    changed = replace(market(calm(), True, 1000), spot_available=False)
    assert act(changed) == [WriteMarket(HOME, Market(False, NOW))]


def test_rule_5_return_only_after_5_minutes_of_spot() -> None:
    assert act(market(with_stand_in(), True, 299)) == []
    assert act(market(with_stand_in(), True, 300)) == [OrderServer(Pool.SPOT)]


def test_rule_5_spot_coming_and_going_every_30_seconds_changes_nothing() -> None:
    state = replace(with_stand_in(), market=None)
    for second in range(0, 1800):
        state = replace(state, spot_available=second // 30 % 2 == 0)
        for action in plan(state, NOW + second, SETTINGS):
            assert isinstance(action, WriteMarket)
            state = replace(state, market=action.market)


def test_rule_5_the_new_server_comes_first_then_one_stand_in_goes() -> None:
    state = market(with_stand_in(), True, 1000)
    starting = with_server(state, "new", pending=True)
    assert act(starting) == []
    joined = replace(with_server(state, "new"), nodes=[*state.nodes, Node("new")])
    assert act(joined) == [BlockNode("stand-in")]
    retiring = blocked(joined, "stand-in")
    assert act(retiring) == [EvictPod("a-spot-0"), EvictPod("b-spot-0")]
    moved = [replace(p, node="new") if p.node == "stand-in" else p for p in state.pods]
    empty = replace(retiring, pods=moved)
    assert act(empty) == [DestroyServer("stand-in")]


def test_rule_5_one_server_at_a_time() -> None:
    state = market(with_stand_in(), True, 1000)
    servers = [replace(s, pool=Pool.ON_DEMAND) if s.id == "spot-1" else s for s in state.servers]
    assert act(replace(state, servers=servers)) == [OrderServer(Pool.SPOT)]


def test_rule_5_waits_while_a_notice_is_open() -> None:
    actions = act(noticed(market(with_stand_in(), True, 1000), "spot-1"))
    assert actions.count(OrderServer(Pool.SPOT)) == 1  # Only the replacement for spot-1.
    assert BlockNode("stand-in") not in actions


def test_rule_6_the_home_server_is_never_retired() -> None:
    state = blocked(calm(), HOME)
    assert DestroyServer(HOME) not in act(replace(state, pods=[]))
