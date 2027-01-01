"""Real AWS: servers come from a launch template, notices from EventBridge through an SQS queue."""

import json
import os
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from ninelives.clouds.base import (
    CloudError,
    CloudUnreachable,
    Notice,
    Pool,
    Server,
    SpotUnavailable,
)

MAX_SERVERS = 6
NOTICE_SECONDS = 120
ON_DEMAND_PRICE = 22_400  # Millionths of a dollar an hour for a t3.small in Mumbai.
# AWS has no way to ask whether Spot can be had. After a refusal, wait this long and ask again.
SPOT_RETRY_SECONDS = 60
# A new server can be missing from AWS's own list for a moment. Until then, trust the order.
ORDER_SECONDS = 60
# A received message stays hidden this long. A restarted autopilot sees it again after that.
HIDE_SECONDS = 15
NO_SPOT = {
    "InsufficientInstanceCapacity",
    "MaxSpotInstanceCountExceeded",
    "SpotMaxPriceTooLow",
    "UnfulfillableCapacity",
}
ALIVE = ("pending", "running")


class AwsCloud:
    def __init__(
        self,
        ec2: Any,
        sqs: Any,
        template: str,
        queue: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._ec2 = ec2
        self._sqs = sqs
        self._template = template
        self._queue = queue
        self._clock = clock
        self._ordered: dict[str, tuple[Pool, float]] = {}
        self._servers: list[Server] | None = None
        self._notices: dict[str, Notice] = {}
        self._spot_refused_at: float | None = None
        self._spot_price: int | None = None

    @classmethod
    def connect(cls) -> "AwsCloud":
        """Inside the cluster. The On-Demand server's instance role gives the access."""
        # The autopilot looks every second, so an answer that takes long is of no use.
        quick = Config(connect_timeout=2, read_timeout=5, retries={"total_max_attempts": 2})
        return cls(
            boto3.client("ec2", config=quick),
            boto3.client("sqs", config=quick),
            os.environ["NINELIVES_AWS_TEMPLATE"],
            os.environ["NINELIVES_AWS_QUEUE"],
        )

    def list_servers(self) -> list[Server]:
        """Only servers with the tag project=ninelives."""
        mine = [{"Name": "tag:project", "Values": ["ninelives"]}]
        answer = _call(self._ec2.describe_instances, Filters=mine)
        found = [item for group in answer["Reservations"] for item in group["Instances"]]
        for item in found:
            self._ordered.pop(item["InstanceId"], None)
        now = self._clock()
        self._ordered = {
            name: (pool, at)
            for name, (pool, at) in self._ordered.items()
            if now - at < ORDER_SECONDS
        }
        self._servers = [
            Server(
                item["InstanceId"],
                Pool.SPOT if item.get("InstanceLifecycle") == "spot" else Pool.ON_DEMAND,
                pending=item["State"]["Name"] == "pending",
            )
            for item in found
            if item["State"]["Name"] in ALIVE
        ] + [Server(name, pool, pending=True) for name, (pool, _) in self._ordered.items()]
        return self._servers

    def read_notices(self) -> list[Notice]:
        servers = self.list_servers() if self._servers is None else self._servers
        alive = {server.id for server in servers}
        answer = _call(
            self._sqs.receive_message,
            QueueUrl=self._queue,
            MaxNumberOfMessages=10,
            VisibilityTimeout=HIDE_SECONDS,
        )
        for message in answer.get("Messages", []):
            notice = _read_notice(message["Body"])
            if notice is None or notice.deadline <= self._clock():
                _call(
                    self._sqs.delete_message,
                    QueueUrl=self._queue,
                    ReceiptHandle=message["ReceiptHandle"],
                )
            # A message about a living server stays in the queue, so a restart does not lose it.
            if notice is not None:
                self._notices[notice.server_id] = notice
        self._notices = {
            name: notice
            for name, notice in self._notices.items()
            if name in alive or notice.deadline > self._clock()
        }
        return [notice for name, notice in self._notices.items() if name in alive]

    def spot_available(self) -> bool:
        refused = self._spot_refused_at
        return refused is None or self._clock() - refused >= SPOT_RETRY_SECONDS

    def prices(self) -> dict[Pool, int]:
        if self._spot_price is None:
            answer = _call(
                self._ec2.describe_spot_price_history,
                InstanceTypes=["t3.small"],
                ProductDescriptions=["Linux/UNIX"],
                StartTime=datetime.fromtimestamp(self._clock()),
            )
            found = [float(item["SpotPrice"]) for item in answer["SpotPriceHistory"]]
            if not found:
                raise CloudError("AWS gives no Spot price for t3.small")
            self._spot_price = round(max(found) * 1_000_000)
        return {Pool.SPOT: self._spot_price, Pool.ON_DEMAND: ON_DEMAND_PRICE}

    def create_server(self, pool: Pool) -> str:
        if len(self.list_servers()) >= MAX_SERVERS:
            raise CloudError(f"The lab never has more than {MAX_SERVERS} servers")
        order: dict[str, Any] = {
            "LaunchTemplate": {"LaunchTemplateId": self._template},
            "MinCount": 1,
            "MaxCount": 1,
        }
        if pool is Pool.SPOT:
            order["InstanceMarketOptions"] = {"MarketType": "spot"}
        try:
            answer = _call(self._ec2.run_instances, **order)
        except SpotUnavailable:
            self._spot_refused_at = self._clock()
            raise
        name = str(answer["Instances"][0]["InstanceId"])
        self._ordered[name] = (pool, self._clock())
        return name

    def destroy_server(self, server_id: str) -> None:
        """The IAM policy allows this only for servers with the project's tag."""
        _call(self._ec2.terminate_instances, InstanceIds=[server_id])


def _call(action: Callable[..., Any], **options: Any) -> Any:
    try:
        return action(**options)
    except ClientError as error:
        kind = SpotUnavailable if error.response["Error"]["Code"] in NO_SPOT else CloudError
        raise kind(str(error)) from error
    except BotoCoreError as error:
        raise CloudUnreachable(f"AWS does not answer: {error}") from error


def _read_notice(body: str) -> Notice | None:
    """EventBridge's 'EC2 Spot Instance Interruption Warning'. None if it is anything else."""
    try:
        event = json.loads(body)
        sent = datetime.fromisoformat(event["time"]).timestamp()
        return Notice(event["detail"]["instance-id"], sent, sent + NOTICE_SECONDS)
    except (ValueError, KeyError, TypeError):
        return None
