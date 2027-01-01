from dataclasses import replace

import pytest

from ninelives.autopilot.planner import Node, Pod
from ninelives.clouds import CloudError, Notice, Pool, Server
from ninelives.experiment.lab import read_summary
from ninelives.experiment.report import as_csv, as_markdown
from ninelives.experiment.runner import Count, Look, TooManyBadRuns, do_all, do_run
from ninelives.experiment.runs import Run, RunStore, Slot, schedule

NAMES = ["home", "spot-0", "spot-1", "spot-2"]


def pods_on(*names: str) -> list[Pod]:
    return [Pod(f"pod-{n}", name, True, True, None) for n, name in enumerate(names)]


class FakeTraffic:
    def __init__(self, lab: "FakeLab") -> None:
        self.lab = lab
        self.stopped = False

    def failed_before(self, moment: float) -> bool:
        return self.lab.early_failure

    def finish(self) -> Count:
        return self.lab.count

    def stop(self) -> None:
        self.stopped = True


class FakeLab:
    """Drains after 8 seconds and has a new server after 12, if the autopilot is on."""

    def __init__(self) -> None:
        self.time = 1000.0
        self.autopilot = False
        self.killed_at: float | None = None
        self.deadline = 0.0
        self.victim = ""
        self.names = list(NAMES)
        self.kill_count = 0
        self.extra_kills = 0
        self.early_failure = False
        self.count = Count(8501, 0, 0)
        self.notices_sent: list[int | None] = []
        self.traffic: list[FakeTraffic] = []
        self.broken = False

    def now(self) -> float:
        return self.time

    def sleep(self, seconds: float) -> None:
        self.time += seconds

    def look(self) -> Look | None:
        names, homes, notices = list(self.names), [n for n in self.names for _ in "ab"], []
        if self.killed_at is not None:
            after = self.time - self.killed_at
            others = [name for name in self.names if name != self.victim]
            if self.autopilot and after >= 8:
                homes = [*others, *others, *others[:2]]
            if self.autopilot and after >= 12:
                names.append("spot-new")
                homes = [*others, *others, "spot-new", "spot-new"]
            if self.time >= self.deadline:
                names.remove(self.victim)
            else:
                notices = [Notice(self.victim, self.killed_at, self.deadline)]
        pools = [Pool.ON_DEMAND if name == "home" else Pool.SPOT for name in names]
        servers = [Server(name, pool) for name, pool in zip(names, pools, strict=True)]
        nodes = [Node(name, True, False, name == "home") for name in names]
        return Look(servers, notices, nodes, pods_on(*homes))

    def switch_autopilot(self, on: bool) -> None:
        if self.broken:
            raise CloudError("kubectl said no")
        self.autopilot = on
        self.killed_at = None  # Whatever was broken is repaired by the next look.

    def kill(self, server: str, notice_seconds: int | None) -> float:
        self.victim, self.killed_at = server, self.time
        self.deadline = self.time + (notice_seconds or 0)
        self.notices_sent.append(notice_seconds)
        self.kill_count += 1 + self.extra_kills
        return self.time

    def kills(self) -> int:
        return self.kill_count

    def start_traffic(self, seconds: int) -> FakeTraffic:
        self.traffic.append(FakeTraffic(self))
        return self.traffic[-1]


def test_the_same_seed_gives_the_same_experiment() -> None:
    slots = schedule(50, 20, seed=1)
    assert slots == schedule(50, 20, seed=1) != schedule(50, 20, seed=2)
    noticed, sudden = slots[:100], slots[100:]
    assert sum(slot.autopilot for slot in noticed) == 50
    assert all(slot.notice for slot in noticed)
    assert len(sudden) == 20 and all(s.autopilot and not s.notice for s in sudden)
    assert {slot.victim for slot in slots} == {0, 1, 2}
    # Really mixed, not one group after the other.
    assert 10 < sum(slot.autopilot for slot in noticed[:50]) < 40


def test_a_run_with_the_autopilot() -> None:
    lab = FakeLab()
    run = do_run(lab, Slot(1, True, True, 2), seed=1)
    assert (run.valid, run.server, run.requests, run.failures) == (True, "spot-2", 8501, 0)
    assert (run.drain_seconds, run.recovery_seconds) == (8, 12)
    assert lab.notices_sent == [30]
    assert lab.killed_at is not None and lab.time == lab.killed_at + 30 + 120
    assert lab.traffic[0].stopped


def test_a_run_without_the_autopilot() -> None:
    lab = FakeLab()
    lab.count = Count(8501, 300, 0)
    run = do_run(lab, Slot(1, False, True, 0), seed=1)
    # The pods stay until their server dies, and nothing comes back in time.
    assert (run.drain_seconds, run.recovery_seconds, run.failures) == (30, None, 300)


def test_a_kill_without_a_notice() -> None:
    lab = FakeLab()
    run = do_run(lab, Slot(1, True, False, 0), seed=1)
    assert lab.notices_sent == [None]
    assert (run.valid, run.drain_seconds, run.recovery_seconds) == (True, None, 12)


def test_pods_on_a_dead_server_are_not_a_recovery() -> None:
    servers = [Server(name, Pool.SPOT) for name in ("a", "b", "c", "new")]
    look = Look(servers, [], [], pods_on("a", "a", "b", "b", "c", "c", "dead", "dead"))
    assert not look.recovered("dead")
    assert not replace(look, pods=pods_on(*"aaabbbcc")).recovered("dead")  # On 3 servers only.
    assert replace(look, pods=pods_on(*"aabbcc", "new", "new")).recovered("dead")


def test_runs_that_do_not_count() -> None:
    def problem(**changes: object) -> str:
        lab = FakeLab()
        for name, value in changes.items():
            setattr(lab, name, value)
        return do_run(lab, Slot(1, True, True, 0), seed=1).problem

    assert problem() == ""
    assert problem(early_failure=True) == "requests failed before the kill"
    assert problem(count=Count(8000, 0, 501)) == "k6 could not send 501 requests"
    assert problem(extra_kills=1) == "somebody else killed a server too"
    assert problem(names=NAMES[:3]) == "the lab did not settle"
    assert problem(broken=True) == "kubectl said no"


def test_a_bad_run_is_kept_and_repeated_and_a_done_one_is_not() -> None:
    store = RunStore(":memory:")
    slots = schedule(1, 1, seed=1)
    store.add(Run(1, slots[0].autopilot, True, 1, 0.0))
    lab = FakeLab()
    lab.early_failure = True

    def save(run: Run) -> None:
        store.add(run)
        lab.early_failure = False

    do_all(lab, slots, 1, store.all(), save)
    assert [(run.slot, run.valid) for run in store.all()] == [
        (1, True),
        (2, False),
        (2, True),
        (3, True),
    ]


def test_it_gives_up_when_nothing_works() -> None:
    lab = FakeLab()
    lab.broken = True
    saved: list[Run] = []
    with pytest.raises(TooManyBadRuns, match="kubectl said no"):
        do_all(lab, schedule(1, 0, seed=1), 1, [], saved.append)
    assert len(saved) == 5


def test_the_report() -> None:
    good = Run(1, True, True, 1, 0.0, "spot-0", 8501, 0, 7.0, 12.0)
    runs = [replace(good, slot=n) for n in range(50)]
    runs += [
        Run(50, False, True, 1, 0.0, "spot-1", 1000, 300, 30.0, None),
        Run(51, False, True, 1, 0.0, "spot-1", 1000, 100, 31.0, 90.0),
        Run(52, True, False, 1, 0.0, "spot-1", 1000, 40, None, 20.0),
        Run(53, True, True, 1, 0.0, problem="the lab did not settle"),
    ]
    text = as_markdown(runs, 54, "ninelives experiment")
    assert "**Not finished: 53 of 54 runs are done.**" in text
    assert "| Runs with at least one failed request | 2 of 2 | 0 of 50 |" in text
    assert "| Failed requests, all runs together | 400 of 2,000 (20.00%) | 0 of 425,050" in text
    assert "| Failed requests in one run: median, worst | 200, 300 | 0, 0 |" in text
    assert "| Drain time: median, worst | 30.5 s, 31.0 s | 7.0 s, 7.0 s |" in text
    assert "90.0 s, 90.0 s (not within the run: 1 of 2)" in text
    assert "With the autopilot on, 0 of 50 runs" in text and "about 6% is still possible" in text
    assert "| Runs with at least one failed request | 1 of 1 |" in text
    assert "- Run 53: the lab did not settle" in text
    lines = as_csv(runs).splitlines()
    assert len(lines) == 55 and lines[-1].startswith("no,53,yes,yes,")


def test_reading_what_k6_reports() -> None:
    text = """
time="2027" level=warning msg="FAILED at 1798748123623: status 502 " source=console
    failed_requests................: 21     0.116631/s
    http_reqs......................: 9001   49.990237/s
    dropped_iterations.............: 0      0/s
"""
    assert read_summary(text) == Count(9001, 21, 0)
    with pytest.raises(CloudError, match="did not report http_reqs"):
        read_summary("level=error")
