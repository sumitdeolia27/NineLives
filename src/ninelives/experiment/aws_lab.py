"""The lab on real AWS: the same runs, but Fault Injection Service sends real Spot interruptions."""

import csv
import json
import random
import subprocess
import time
from pathlib import Path
from statistics import median
from typing import Any

import boto3
import botocore.session
from botocore.credentials import RefreshableCredentials
from botocore.exceptions import BotoCoreError, ClientError

from ninelives.autopilot.kube import KubeError
from ninelives.clouds import CloudError
from ninelives.clouds.aws import NOTICE_SECONDS, AwsCloud
from ninelives.config import STATE_DIR
from ninelives.experiment.lab import DOCS, K6Traffic, check_no_traffic, connect_kube
from ninelives.experiment.report import as_csv
from ninelives.experiment.runner import NOTICE_SECONDS as LAPTOP_NOTICE_SECONDS
from ninelives.experiment.runner import Look, TooManyBadRuns, do_all
from ninelives.experiment.runs import Run, RunStore, Slot

LAB_FILE = STATE_DIR / "aws.json"
START_SECONDS = 60  # Fault Injection Service needs some seconds before it sends the notice.


def laptop_session(region: str) -> boto3.Session:
    """Use what 'aws login' gave. These keys live for minutes, so ask again when they run out."""

    def fetch() -> dict[str, str]:
        command = ["aws", "configure", "export-credentials", "--format", "process"]
        done = subprocess.run(command, capture_output=True, text=True)
        if done.returncode != 0:
            raise CloudError(f"Run 'aws login' first. {done.stderr.strip()}")
        keys = json.loads(done.stdout)
        return {
            "access_key": keys["AccessKeyId"],
            "secret_key": keys["SecretAccessKey"],
            "token": keys["SessionToken"],
            "expiry_time": keys["Expiration"],
        }

    session = botocore.session.get_session()
    session._credentials = RefreshableCredentials.create_from_metadata(fetch(), fetch, "aws-login")
    return boto3.Session(botocore_session=session, region_name=region)


class AwsLab:
    def __init__(self, lab: dict[str, str], session: Any) -> None:
        self._ec2, self._fis = session.client("ec2"), session.client("fis")
        # Reads servers only. The notices in the queue are for the autopilot.
        self._cloud = AwsCloud(self._ec2, session.client("sqs"), lab["template"], lab["queue"])
        self._kube = connect_kube(STATE_DIR / "aws-kubeconfig")
        self._template = lab["interruption"]
        self._url = f"http://{lab['address']}/"
        self._dead: set[str] = set()

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def look(self) -> Look | None:
        try:
            pods = [pod for pod in self._kube.pods() if pod.app]
            return Look(self._cloud.list_servers(), [], self._kube.nodes(), pods)
        except (KubeError, CloudError):
            return None

    def switch_autopilot(self, on: bool) -> None:
        """Always on here. 'make aws-up' started it."""

    def kill(self, server: str, notice_seconds: int | None) -> float:
        tag = [{"Key": "victim", "Value": "yes"}]
        try:
            self._ec2.create_tags(Resources=[server], Tags=tag)
            try:
                return self._interrupt()
            except BaseException:
                self._ec2.delete_tags(Resources=[server], Tags=tag)
                raise
        except (ClientError, BotoCoreError) as error:
            raise CloudError(str(error)) from error

    def _interrupt(self) -> float:
        started = self._fis.start_experiment(
            experimentTemplateId=self._template, tags={"project": "ninelives"}
        )
        give_up = self.now() + START_SECONDS
        while self.now() < give_up:
            seen = self._fis.get_experiment(id=started["experiment"]["id"])["experiment"]
            action = seen["actions"]["interrupt"]
            if seen["state"]["status"] in ("failed", "stopped", "cancelled"):
                raise CloudError(f"No interruption: {seen['state'].get('reason', 'unknown')}")
            if "startTime" in action and action["state"]["status"] in ("running", "completed"):
                return float(action["startTime"].timestamp())
            self.sleep(1)
        raise CloudError("Fault Injection Service sent no interruption in time")

    def kills(self) -> int:
        """How many of the lab's servers have died, as far as we ever saw."""
        filters = [
            {"Name": "tag:project", "Values": ["ninelives"]},
            {"Name": "instance-state-name", "Values": ["shutting-down", "terminated"]},
        ]
        try:
            answer = self._ec2.describe_instances(Filters=filters)
        except (ClientError, BotoCoreError) as error:
            raise CloudError(str(error)) from error
        # AWS forgets dead servers after about an hour, so remember them here.
        self._dead |= {i["InstanceId"] for g in answer["Reservations"] for i in g["Instances"]}
        return len(self._dead)

    def start_traffic(self, seconds: int) -> K6Traffic:
        return K6Traffic(seconds, self._url)


def run_aws_experiment(runs: int, seed: int = 2027) -> None:
    check_no_traffic()
    try:
        lab = json.loads(LAB_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CloudError("There is no AWS lab. Run 'make aws-up' first.") from None
    dice = random.Random(seed)
    slots = [Slot(n, True, True, dice.randrange(3)) for n in range(1, runs + 1)]
    store = RunStore(STATE_DIR / f"aws-experiment-{runs}-{seed}.db")

    def save(run: Run) -> None:
        store.add(run)
        done = store.all()
        write(DOCS / "aws-results.csv", as_csv(done))
        write(DOCS / "aws-results.md", as_aws_markdown(done, runs, read_laptop_runs()))
        result = f"{run.failures} of {run.requests} failed" if run.valid else f"BAD: {run.problem}"
        print(f"{time.strftime('%H:%M:%S')} {run.slot}/{runs} {run.server}: {result}", flush=True)

    try:
        # Every try costs money, so give up sooner than on the laptop.
        real = AwsLab(lab, laptop_session(lab["region"]))
        do_all(real, slots, seed, store.all(), save, 2, NOTICE_SECONDS)
    except TooManyBadRuns as error:
        raise CloudError(str(error)) from None
    print("Done. See docs/aws-results.md. Now run 'make aws-down'.")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def read_laptop_runs(path: Path = DOCS / "results.csv") -> list[Run]:
    """The laptop's runs with the autopilot and a notice, to put next to these."""
    with path.open(encoding="utf-8", newline="") as file:
        rows = [
            row
            for row in csv.DictReader(file)
            if row["valid"] == row["autopilot"] == row["notice"] == "yes"
        ]
    return [
        Run(
            slot=int(row["slot"]),
            autopilot=True,
            notice=True,
            seed=int(row["seed"]),
            started=float(row["started"]),
            server=row["server"],
            requests=int(row["requests"]),
            failures=int(row["failures"]),
            drain_seconds=float(row["drain_seconds"]) if row["drain_seconds"] else None,
            recovery_seconds=float(row["recovery_seconds"]) if row["recovery_seconds"] else None,
        )
        for row in rows
    ]


def as_aws_markdown(runs: list[Run], planned: int, laptop: list[Run]) -> str:
    valid, bad = [run for run in runs if run.valid], [run for run in runs if not run.valid]
    lines = [
        "# Results on real AWS",
        "",
        f"Written by `ninelives aws-experiment --runs {planned}`. Do not edit by hand.",
        "AWS Fault Injection Service sent real Spot interruptions to t3.small servers in Mumbai."
        " Every run, the bad ones too, is in [aws-results.csv](aws-results.csv).",
        "",
    ]
    if len(valid) < planned:
        lines += [f"**Not finished: {len(valid)} of {planned} interruptions are done.**", ""]
    lines += [
        "| Measure, with the autopilot on | Laptop | AWS |",
        "| --- | --- | --- |",
        f"| Interruptions | {len(laptop)} | {len(valid)} |",
        f"| Notice time | {LAPTOP_NOTICE_SECONDS} s | {NOTICE_SECONDS} s |",
        f"| Runs with at least one failed request | {_hit(laptop)} | {_hit(valid)} |",
        f"| Failed requests | {_failed(laptop)} | {_failed(valid)} |",
        f"| Drain time: median, worst | {_times(laptop, 'drain_seconds')}"
        f" | {_times(valid, 'drain_seconds')} |",
        f"| Replacement time: median, worst | {_times(laptop, 'recovery_seconds')}"
        f" | {_times(valid, 'recovery_seconds')} |",
        "",
        "Replacement time runs from the notice until 8 app pods are ready on 4 servers again. The"
        " requests to AWS cross the internet from a laptop, so a failure there can also be the"
        " connection's fault.",
        "",
        "## Each interruption",
        "",
        "| Run | Server | Failed requests | Drain time | Replacement time |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {run.slot} | {run.server} | {run.failures} of {run.requests:,}"
        f" | {_times([run], 'drain_seconds', 1)} | {_times([run], 'recovery_seconds', 1)} |"
        for run in valid
    ]
    if bad:
        lines += ["", "## Runs that do not count", ""]
        lines += [f"- Run {run.slot}: {run.problem}" for run in bad]
    return "\n".join(lines) + "\n"


def _hit(runs: list[Run]) -> str:
    return f"{sum(run.failures > 0 for run in runs)} of {len(runs)}"


def _failed(runs: list[Run]) -> str:
    return f"{sum(run.failures for run in runs):,} of {sum(run.requests for run in runs):,}"


def _times(runs: list[Run], name: str, numbers: int = 2) -> str:
    known = [value for run in runs if (value := getattr(run, name)) is not None]
    if not known:
        return "not within the run" if runs else "–"
    text = ", ".join(f"{value:.1f} s" for value in (median(known), max(known))[:numbers])
    missing = len(runs) - len(known)
    return f"{text} (not within the run: {missing})" if missing else text
