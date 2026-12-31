"""Write docs/results.md and docs/results.csv. Nobody types these numbers by hand."""

import csv
import io
import time
from collections.abc import Callable
from dataclasses import fields
from statistics import median

from ninelives.experiment.runner import AFTER_SECONDS, BEFORE_SECONDS, NOTICE_SECONDS
from ninelives.experiment.runs import Run


def as_csv(runs: list[Run]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    names = [field.name for field in fields(Run)]
    writer.writerow(["valid", *names])
    for run in runs:
        values = [getattr(run, name) for name in names]
        writer.writerow(_plain(value) for value in [run.valid, *values])
    return out.getvalue()


def _plain(value: object) -> object:
    return {True: "yes", False: "no"}[value] if isinstance(value, bool) else value


def as_markdown(runs: list[Run], planned: int, command: str) -> str:
    valid = [run for run in runs if run.valid]
    off = [run for run in valid if run.notice and not run.autopilot]
    on = [run for run in valid if run.notice and run.autopilot]
    sudden = [run for run in valid if not run.notice]
    bad = [run for run in runs if not run.valid]
    days = sorted({time.strftime("%Y-%m-%d", time.localtime(run.started)) for run in runs})
    lines = [
        "# Results",
        "",
        f"Written by `{command}`. Do not edit by hand.",
        f"Runs from {days[0]} to {days[-1]}, on a laptop with k3d. Every run, the bad ones too,"
        " is in [results.csv](results.csv).",
        "",
    ]
    if len(valid) < planned:
        lines += [f"**Not finished: {len(valid)} of {planned} runs are done.**", ""]
    lines += [
        f"## One kill with {NOTICE_SECONDS} seconds of notice",
        "",
        *_table({"Autopilot off": off, "Autopilot on": on}, drain=True),
        "",
        *_never_say_never({"off": off, "on": on}),
        "## One kill without any notice",
        "",
        "The autopilot is on, but nobody warns it.",
        "",
        *_table({"Autopilot on": sudden}, drain=False),
        "",
        "## How it was measured",
        "",
        f"- Each run starts with 4 servers and 2 app pods on each. k6 sends 50 requests a second"
        f" for {BEFORE_SECONDS} seconds, then one random Spot server is killed. The traffic goes on"
        f" for {AFTER_SECONDS} seconds after the server is gone.",
        "- A request fails if it gets an error or anything but status 200, or takes more than"
        " 2 seconds. Nothing retries.",
        "- Drain time: from the notice until the last app pod has left the server. A server that"
        " dies with its pods counts as empty at that moment.",
        "- Recovery time: from the notice, or from the kill if there was none, until 8 app pods are"
        " ready on 4 servers.",
        "",
        "## Runs that do not count",
        "",
    ]
    if not bad:
        lines.append("None.")
    else:
        lines += [f"{len(bad)} runs were repeated:", ""]
        lines += [f"- Run {run.slot}: {run.problem}" for run in bad]
    return "\n".join(lines) + "\n"


def _table(groups: dict[str, list[Run]], drain: bool) -> list[str]:
    rows: list[tuple[str, Callable[[list[Run]], str]]] = [
        ("Runs with at least one failed request", _runs_with_failures),
        ("Failed requests, all runs together", _failures),
        ("Failed requests in one run: median, worst", _failures_in_one_run),
    ]
    if drain:
        rows.append(("Drain time: median, worst", lambda runs: _times(runs, "drain_seconds")))
    rows.append(("Recovery time: median, worst", lambda runs: _times(runs, "recovery_seconds")))
    lines = [f"| Measure | {' | '.join(groups)} |", "| --- |" + " --- |" * len(groups)]
    for title, cell in rows:
        cells = [cell(runs) if runs else "–" for runs in groups.values()]
        lines.append(f"| {title} | {' | '.join(cells)} |")
    return lines


def _runs_with_failures(runs: list[Run]) -> str:
    return f"{sum(run.failures > 0 for run in runs)} of {len(runs)}"


def _failures(runs: list[Run]) -> str:
    failed, sent = sum(run.failures for run in runs), sum(run.requests for run in runs)
    return f"{failed:,} of {sent:,} ({failed / sent:.2%})"


def _failures_in_one_run(runs: list[Run]) -> str:
    failures = [run.failures for run in runs]
    return f"{median(failures):g}, {max(failures)}"


def _times(runs: list[Run], name: str) -> str:
    known = [value for run in runs if (value := getattr(run, name)) is not None]
    missing = len(runs) - len(known)
    if not known:
        return f"not within the run, {missing} of {len(runs)}"
    text = f"{median(known):.1f} s, {max(known):.1f} s"
    return f"{text} (not within the run: {missing} of {len(runs)})" if missing else text


def _never_say_never(groups: dict[str, list[Run]]) -> list[str]:
    """No failures in n runs still allow a true rate of 1 - 0.05^(1/n), with 95% confidence."""
    return [
        line
        for name, runs in groups.items()
        if runs and not any(run.failures for run in runs)
        for line in (
            f"With the autopilot {name}, 0 of {len(runs)} runs had a failed request. That is not"
            f" the same as never: with {len(runs)} runs, a true rate of up to about"
            f" {1 - 0.05 ** (1 / len(runs)):.0%} is still possible.",
            "",
        )
    ]
