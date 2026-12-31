"""Run the dashboard in this terminal: python -m ninelives.dashboard"""

import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import httpx2
import uvicorn

from ninelives.cli import switch_autopilot
from ninelives.clouds import CloudError
from ninelives.clouds.local import LocalCloud
from ninelives.config import STATE_DIR
from ninelives.dashboard.api import create_app
from ninelives.dashboard.charts import ChartReader
from ninelives.dashboard.watch import Watcher

PORT = 8070
K6_URL = "http://127.0.0.1:6565"
PROMETHEUS_URL = "http://127.0.0.1:9090"
BOARD = Path("deploy/monitoring/board.json")
PAGE = Path("dashboard/dist")
LOOK_SECONDS = 0.3


def count_pods() -> dict[str, int] | None:
    """How many pods of the app each server has."""
    command = ["kubectl", "--kubeconfig", str(STATE_DIR / "kubeconfig"), "get", "pods"]
    command += ["--selector", "app=app", "--output"]
    command += [r'jsonpath={range .items[*]}{.spec.nodeName}{"\n"}{end}', "--request-timeout=3s"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Counter(done.stdout.split()) if done.returncode == 0 else None


def main() -> None:
    cloud = LocalCloud.connect()
    k6 = httpx2.Client(base_url=K6_URL, trust_env=False, timeout=1)
    watcher = Watcher(cloud, k6, count_pods, time.time)
    prometheus = httpx2.Client(base_url=PROMETHEUS_URL, trust_env=False, timeout=3)

    def repeat(look: Callable[[], None]) -> None:
        while True:
            look()
            time.sleep(LOOK_SECONDS)

    for look in (watcher.look, watcher.look_at_pods):
        threading.Thread(target=repeat, args=(look,), daemon=True).start()
    app = create_app(
        watcher,
        ChartReader(prometheus, BOARD, time.time).read,
        cloud.kill,
        lambda on: switch_autopilot(cloud, on),
        token=secrets.token_urlsafe(32),
        page=PAGE,
    )
    url = f"http://127.0.0.1:{PORT}/"
    if "--open" in sys.argv:
        threading.Timer(1, webbrowser.open, [url]).start()
    print(f"Dashboard: {url}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    try:
        main()
    except CloudError as error:
        sys.exit(f"dashboard: {error}")
