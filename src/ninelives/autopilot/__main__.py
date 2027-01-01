"""Run the autopilot inside the cluster: python -m ninelives.autopilot"""

import logging
import os
import signal
import threading
import time

from prometheus_client import REGISTRY, start_http_server

from ninelives.autopilot.kube import Kube
from ninelives.autopilot.loop import Autopilot
from ninelives.autopilot.metrics import RecordMetrics
from ninelives.clouds import Cloud
from ninelives.clouds.aws import AwsCloud
from ninelives.clouds.local import LocalCloud
from ninelives.config import load_settings
from ninelives.records import Records

METRICS_PORT = 9000


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    for noisy in ("httpx2", "httpcore2", "botocore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    kube = Kube.in_cluster(
        os.environ["KUBERNETES_SERVICE_HOST"],
        os.environ["KUBERNETES_SERVICE_PORT"],
        os.environ["APP_NAMESPACE"],
    )
    records = Records(os.environ["NINELIVES_DB"])
    REGISTRY.register(RecordMetrics(records, time.time))
    on_aws = os.environ.get("NINELIVES_CLOUD") == "aws"
    cloud: Cloud = AwsCloud.connect() if on_aws else LocalCloud.connect()
    autopilot = Autopilot(kube, cloud, load_settings(), time.time, records)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    start_http_server(METRICS_PORT)
    logging.info("autopilot on")
    while not stop.wait(1):
        autopilot.run_once()
    logging.info("autopilot off")


if __name__ == "__main__":
    main()
