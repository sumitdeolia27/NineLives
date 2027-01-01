"""The real lab: the k3d cluster, the fake cloud and k6."""

import base64
import json
import re
import socket
import ssl
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import httpx2

from ninelives.autopilot.kube import Kube, KubeError
from ninelives.clouds import CloudError
from ninelives.clouds.local import LocalCloud
from ninelives.config import STATE_DIR
from ninelives.experiment.report import as_csv, as_markdown
from ninelives.experiment.runner import Count, Look, TooManyBadRuns, do_all
from ninelives.experiment.runs import Run, RunStore, schedule

DOCS = Path("docs")
LOG = STATE_DIR / "experiment-k6.log"
K6_PORT = 6565
THRESHOLDS_FAILED = 99  # k6's exit code when requests failed. That is a result, not an error.


def connect_kube(kubeconfig: Path = STATE_DIR / "kubeconfig") -> Kube:
    """Read the cluster's address and certificates from its own kubeconfig."""
    command = ["kubectl", "--kubeconfig", str(kubeconfig), "config", "view"]
    done = subprocess.run([*command, "--raw", "--output=json"], capture_output=True, text=True)
    if done.returncode != 0:
        raise CloudError(done.stderr.strip())
    config = json.loads(done.stdout)
    cluster, user = config["clusters"][0]["cluster"], config["users"][0]["user"]

    def decode(text: str) -> str:
        return base64.b64decode(text).decode()

    trust = ssl.create_default_context(cadata=decode(cluster["certificate-authority-data"]))
    pem = STATE_DIR / "kube.pem"  # Python can load a client certificate only from a file.
    pem.touch(mode=0o600)
    pem.write_text(decode(user["client-certificate-data"]) + decode(user["client-key-data"]))
    trust.load_cert_chain(pem)
    pem.unlink()
    client = httpx2.Client(base_url=cluster["server"], verify=trust, trust_env=False)
    return Kube(client, "default")


class K6Traffic:
    def __init__(self, seconds: int, url: str = "http://127.0.0.1:8080/") -> None:
        command = ["k6", "run", "--quiet", "--address", f"127.0.0.1:{K6_PORT}"]
        command += ["-e", f"DURATION={seconds}s", "-e", f"URL={url}", "load/steady.js"]
        with LOG.open("w", encoding="utf-8") as out:
            self._process = subprocess.Popen(command, stdout=out, stderr=out)
        self._seconds = seconds

    def failed_before(self, moment: float) -> bool:
        times = re.findall(r"FAILED at (\d+)", LOG.read_text(encoding="utf-8"))
        return any(int(time) / 1000 < moment for time in times)

    def finish(self) -> Count:
        try:
            code = self._process.wait(timeout=self._seconds + 60)
        except subprocess.TimeoutExpired:
            raise CloudError("k6 did not stop in time") from None
        if code not in (0, THRESHOLDS_FAILED):
            raise CloudError(f"k6 stopped with code {code}. See {LOG}")
        return read_summary(LOG.read_text(encoding="utf-8"))

    def stop(self) -> None:
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait()


def read_summary(text: str) -> Count:
    def count(name: str) -> int:
        found = re.search(rf"^ *{name}\.*: *(\d+)", text, re.MULTILINE)
        if not found:
            raise CloudError(f"k6 did not report {name}. See {LOG}")
        return int(found[1])

    return Count(count("http_reqs"), count("failed_requests"), count("dropped_iterations"))


class RealLab:
    def __init__(self, cloud: LocalCloud, switch: Callable[[LocalCloud, bool], str]) -> None:
        self._cloud = cloud
        self._switch = switch
        self._kube = connect_kube()

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def look(self) -> Look | None:
        try:
            pods = [pod for pod in self._kube.pods() if pod.app]
            servers, notices = self._cloud.list_servers(), self._cloud.read_notices()
            return Look(servers, notices, self._kube.nodes(), pods)
        except (KubeError, CloudError):
            return None

    def switch_autopilot(self, on: bool) -> None:
        self._switch(self._cloud, on)

    def kill(self, server: str, notice_seconds: int | None) -> float:
        now = self.now()
        sent = self._cloud.kill(server, notice_seconds is not None, notice_seconds)
        return sent.sent_at if sent else now

    def kills(self) -> int:
        return self._cloud.kills()

    def start_traffic(self, seconds: int) -> K6Traffic:
        return K6Traffic(seconds)


def check_no_traffic() -> None:
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", K6_PORT)) == 0:
            raise CloudError("k6 is already running. Stop 'make demo' first.")


def run_experiment(
    cloud: LocalCloud,
    switch: Callable[[LocalCloud, bool], str],
    runs: int,
    sudden: int,
    seed: int,
) -> None:
    check_no_traffic()
    if not cloud.spot_available():
        raise CloudError("Spot is off. Run 'ninelives market --spot on' first.")
    slots = schedule(runs, sudden, seed)
    # Another plan gets another file, so a short trial never mixes with the real thing.
    store = RunStore(STATE_DIR / f"experiment-{runs}-{sudden}-{seed}.db")
    command = f"ninelives experiment --runs {runs} --sudden {sudden} --seed {seed}"

    def write_report() -> None:
        DOCS.mkdir(exist_ok=True)
        done = store.all()
        for name, text in {
            "results.md": as_markdown(done, len(slots), command),
            "results.csv": as_csv(done),
        }.items():
            (DOCS / name).write_text(text, encoding="utf-8", newline="\n")

    def save(run: Run) -> None:
        store.add(run)
        write_report()
        mode = f"autopilot {'on' if run.autopilot else 'off'}{'' if run.notice else ', no notice'}"
        result = f"{run.failures} of {run.requests} failed" if run.valid else f"BAD: {run.problem}"
        print(f"{time.strftime('%H:%M:%S')} {run.slot}/{len(slots)} {mode}: {result}", flush=True)

    try:
        do_all(RealLab(cloud, switch), slots, seed, store.all(), save)
    except TooManyBadRuns as error:
        raise CloudError(str(error)) from None
    except KeyboardInterrupt:
        raise CloudError("Stopped. The same command goes on from here.") from None
    finally:
        switch(cloud, True)
    print("Done. See docs/results.md")
