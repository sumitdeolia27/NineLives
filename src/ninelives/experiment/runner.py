"""One run: reset, 20 seconds of traffic, one kill, and two more minutes of traffic."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

from ninelives.autopilot.planner import Node, Pod
from ninelives.clouds import CloudError, Notice, Pool, Server
from ninelives.experiment.runs import Run, Slot

PODS = 8
SERVERS = 4
BEFORE_SECONDS = 20
NOTICE_SECONDS = 30
AFTER_SECONDS = 120
LOOK_SECONDS = 0.5
STEADY_SECONDS = 5  # The lab must look right for this long before a run starts.
SETTLE_SECONDS = 600


@dataclass(frozen=True)
class Look:
    servers: list[Server]
    notices: list[Notice]
    nodes: list[Node]
    pods: list[Pod]  # Only the app's.

    def settled(self) -> bool:
        """4 servers, 2 ready pods on each, and nothing going on."""
        names = {server.id for server in self.servers}
        spread = Counter(pod.node for pod in self.pods)
        return (
            sorted(server.pool for server in self.servers)
            == [Pool.ON_DEMAND] + [Pool.SPOT] * (SERVERS - 1)
            and not any(server.pending for server in self.servers)
            and not self.notices
            and {node.name for node in self.nodes} == names
            and all(node.ready and not node.blocked for node in self.nodes)
            and all(pod.ready and pod.stopping_grace is None for pod in self.pods)
            and spread == dict.fromkeys(names, PODS // SERVERS)
        )

    def drained(self, victim: str) -> bool:
        """The last app pod has left the server, or the server is gone and its pods with it."""
        return not self._exists(victim) or all(pod.node != victim for pod in self.pods)

    def recovered(self, victim: str) -> bool:
        """8 ready pods on 4 servers, the dying one not counted.

        Kubernetes calls the pods of a dead server ready for about 50 seconds more. So a pod counts
        only if its server still exists.
        """
        homes = [
            pod.node
            for pod in self.pods
            if pod.ready
            and pod.stopping_grace is None
            and pod.node is not None
            and pod.node != victim
            and self._exists(pod.node)
        ]
        return len(homes) >= PODS and len(set(homes)) >= SERVERS

    def _exists(self, name: str) -> bool:
        return any(server.id == name for server in self.servers)


@dataclass(frozen=True)
class Count:
    """What k6 counted."""

    requests: int
    failures: int
    never_sent: int


class Traffic(Protocol):
    def failed_before(self, moment: float) -> bool: ...

    def finish(self) -> Count: ...

    def stop(self) -> None: ...


class Lab(Protocol):
    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...

    def look(self) -> Look | None:
        """None if Kubernetes or the cloud did not answer this time."""
        ...

    def switch_autopilot(self, on: bool) -> None: ...

    def kill(self, server: str, notice_seconds: int | None) -> float:
        """Send the notice, or kill at once without one. Returns when that was."""
        ...

    def kills(self) -> int: ...

    def start_traffic(self, seconds: int) -> Traffic: ...


def reset(lab: Lab, autopilot: bool) -> bool:
    """Let the autopilot repair the lab, then switch it to what the run needs."""
    lab.switch_autopilot(True)
    if not _wait_until_steady(lab):
        return False
    if not autopilot:
        lab.switch_autopilot(False)
        return _wait_until_steady(lab)
    return True


def _wait_until_steady(lab: Lab) -> bool:
    give_up = lab.now() + SETTLE_SECONDS
    since: float | None = None
    while lab.now() < give_up:
        look = lab.look()
        if look is None or not look.settled():
            since = None
        elif since is None:
            since = lab.now()
        elif lab.now() - since >= STEADY_SECONDS:
            return True
        lab.sleep(LOOK_SECONDS)
    return False


def do_run(lab: Lab, slot: Slot, seed: int, notice_seconds: int = NOTICE_SECONDS) -> Run:
    run = Run(slot.number, slot.autopilot, slot.notice, seed, lab.now())
    try:
        return _do_run(lab, slot, run, notice_seconds if slot.notice else 0)
    except CloudError as error:  # One hiccup must not end a whole night of runs.
        return replace(run, problem=str(error))


def _do_run(lab: Lab, slot: Slot, run: Run, notice_seconds: int) -> Run:
    if not reset(lab, slot.autopilot):
        return replace(run, problem="the lab did not settle")
    look = lab.look()
    if look is None:
        return replace(run, problem="the lab did not answer")
    spot = sorted(server.id for server in look.servers if server.pool is Pool.SPOT)
    run = replace(run, started=lab.now(), server=spot[slot.victim])

    kills = lab.kills()
    traffic = lab.start_traffic(BEFORE_SECONDS + notice_seconds + AFTER_SECONDS)
    try:
        lab.sleep(BEFORE_SECONDS)
        if traffic.failed_before(lab.now()):
            return replace(run, problem="requests failed before the kill")
        killed = lab.kill(run.server, notice_seconds or None)
        run = _watch(lab, run, killed, killed + notice_seconds + AFTER_SECONDS)
        count = traffic.finish()
    finally:
        traffic.stop()
    run = replace(run, requests=count.requests, failures=count.failures)
    if traffic.failed_before(killed):
        return replace(run, problem="requests failed before the kill")
    if count.never_sent:
        return replace(run, problem=f"k6 could not send {count.never_sent} requests")
    if lab.kills() != kills + 1:
        return replace(run, problem="somebody else killed a server too")
    return run


def _watch(lab: Lab, run: Run, killed: float, until: float) -> Run:
    while lab.now() < until:
        look = lab.look()
        if look is not None:
            after = round(lab.now() - killed, 1)
            # Without a notice there is nothing to drain: the pods die with their server.
            if run.notice and run.drain_seconds is None and look.drained(run.server):
                run = replace(run, drain_seconds=after)
            if run.recovery_seconds is None and look.recovered(run.server):
                run = replace(run, recovery_seconds=after)
        lab.sleep(LOOK_SECONDS)
    return run


class TooManyBadRuns(Exception):
    pass


def do_all(
    lab: Lab,
    slots: list[Slot],
    seed: int,
    done: list[Run],
    save: Callable[[Run], None],
    most_bad_runs: int = 5,
    notice_seconds: int = NOTICE_SECONDS,
) -> None:
    """Do every slot that has no valid run yet. A run that does not count is kept and repeated."""
    finished = {run.slot for run in done if run.valid}
    for slot in slots:
        bad = 0
        while slot.number not in finished:
            run = do_run(lab, slot, seed, notice_seconds)
            save(run)
            if run.valid:
                finished.add(slot.number)
                continue
            bad += 1
            if bad == most_bad_runs:
                raise TooManyBadRuns(f"{bad} bad runs in a row. The last one: {run.problem}")
