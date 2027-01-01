"""The AWS side, without AWS. botocore's Stubber checks each request against AWS's API model."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import boto3
import pytest
from botocore.exceptions import EndpointConnectionError
from botocore.stub import ANY, Stubber

from ninelives.clouds import CloudError, CloudUnreachable, Notice, Pool, Server, SpotUnavailable
from ninelives.clouds.aws import AwsCloud
from ninelives.experiment.aws_lab import AwsLab, as_aws_markdown
from ninelives.experiment.runs import Run

FILTER = {"Filters": [{"Name": "tag:project", "Values": ["ninelives"]}]}
SENT = datetime(2027, 1, 1, 10, 0, tzinfo=UTC).timestamp()
QUEUE = "https://sqs.ap-south-1.amazonaws.com/123456789012/ninelives-notices"


class Aws:
    def __init__(self) -> None:
        keys = {"aws_access_key_id": "x", "aws_secret_access_key": "x"}
        ec2, sqs, fis = (
            boto3.client(name, region_name="ap-south-1", **keys) for name in ("ec2", "sqs", "fis")
        )
        self.now = SENT
        self.clients = {"ec2": ec2, "sqs": sqs, "fis": fis}
        self.ec2, self.sqs, self.fis = Stubber(ec2), Stubber(sqs), Stubber(fis)
        self.cloud = AwsCloud(ec2, sqs, "lt-1", QUEUE, lambda: self.now)

    def has(self, *servers: tuple[str, str, str | None]) -> None:
        """What the next look at the servers shows."""
        found = [
            {"InstanceId": name, "State": {"Name": state}}
            | ({"InstanceLifecycle": lifecycle} if lifecycle else {})
            for name, state, lifecycle in servers
        ]
        answer = {"Reservations": [{"Instances": [item]} for item in found]}
        self.ec2.add_response("describe_instances", answer, FILTER)

    def queue_holds(self, *bodies: str) -> None:
        messages = [{"Body": body, "ReceiptHandle": f"r{n}"} for n, body in enumerate(bodies)]
        self.sqs.add_response(
            "receive_message",
            {"Messages": messages},
            {"QueueUrl": QUEUE, "MaxNumberOfMessages": 10, "VisibilityTimeout": 15},
        )


@pytest.fixture
def aws() -> Iterator[Aws]:
    aws = Aws()
    with aws.ec2, aws.sqs, aws.fis:
        yield aws
        for stub in (aws.ec2, aws.sqs, aws.fis):
            stub.assert_no_pending_responses()


def warning(server: str) -> str:
    return json.dumps(
        {
            "detail-type": "EC2 Spot Instance Interruption Warning",
            "time": "2027-01-01T10:00:00Z",
            "detail": {"instance-id": server, "instance-action": "terminate"},
        }
    )


HOME = ("i-home", "running", None)
SPOT = ("i-spot", "running", "spot")


def test_servers(aws: Aws) -> None:
    aws.has(HOME, SPOT, ("i-new", "pending", "spot"), ("i-old", "shutting-down", "spot"))
    assert aws.cloud.list_servers() == [
        Server("i-home", Pool.ON_DEMAND),
        Server("i-spot", Pool.SPOT),
        Server("i-new", Pool.SPOT, pending=True),
    ]


def order_spot(aws: Aws) -> None:
    aws.ec2.add_response(
        "run_instances",
        {"Instances": [{"InstanceId": "i-new"}]},
        {
            "LaunchTemplate": {"LaunchTemplateId": "lt-1"},
            "MinCount": 1,
            "MaxCount": 1,
            "InstanceMarketOptions": {"MarketType": "spot"},
        },
    )


def test_a_new_server_counts_before_aws_lists_it(aws: Aws) -> None:
    aws.has(HOME)
    order_spot(aws)
    assert aws.cloud.create_server(Pool.SPOT) == "i-new"
    aws.has(HOME)  # AWS's list is a moment behind. Without the memory, it would be ordered twice.
    assert Server("i-new", Pool.SPOT, pending=True) in aws.cloud.list_servers()
    aws.has(HOME, ("i-new", "terminated", "spot"))  # Seen, and dead: now believe AWS.
    assert [server.id for server in aws.cloud.list_servers()] == ["i-home"]
    aws.has(HOME)
    assert [server.id for server in aws.cloud.list_servers()] == ["i-home"]


def test_an_order_that_never_shows_up_is_forgotten(aws: Aws) -> None:
    aws.has(HOME)
    order_spot(aws)
    aws.cloud.create_server(Pool.SPOT)
    aws.now += 60
    aws.has(HOME)
    assert [server.id for server in aws.cloud.list_servers()] == ["i-home"]


def test_on_demand_is_ordered_without_the_spot_market(aws: Aws) -> None:
    aws.has(HOME)
    plain = {"LaunchTemplate": {"LaunchTemplateId": "lt-1"}, "MinCount": 1, "MaxCount": 1}
    aws.ec2.add_response("run_instances", {"Instances": [{"InstanceId": "i-od"}]}, plain)
    assert aws.cloud.create_server(Pool.ON_DEMAND) == "i-od"


def test_never_more_than_6_servers(aws: Aws) -> None:
    aws.has(HOME, *[(f"i-{n}", "running", "spot") for n in range(5)])
    with pytest.raises(CloudError, match="never has more than 6"):
        aws.cloud.create_server(Pool.SPOT)


def test_spot_has_run_out_and_is_tried_again_later(aws: Aws) -> None:
    aws.has(HOME)
    aws.ec2.add_client_error("run_instances", "InsufficientInstanceCapacity")
    assert aws.cloud.spot_available()
    with pytest.raises(SpotUnavailable):
        aws.cloud.create_server(Pool.SPOT)
    assert not aws.cloud.spot_available()
    aws.now += 60
    assert aws.cloud.spot_available()


def test_other_refusals_do_not_mean_that_spot_is_out(aws: Aws) -> None:
    aws.has(HOME)
    aws.ec2.add_client_error("run_instances", "UnauthorizedOperation")
    with pytest.raises(CloudError) as caught:
        aws.cloud.create_server(Pool.SPOT)
    assert type(caught.value) is CloudError and aws.cloud.spot_available()


def test_a_notice_is_kept_until_the_server_is_gone(aws: Aws) -> None:
    aws.has(HOME, SPOT)
    aws.cloud.list_servers()
    aws.queue_holds(warning("i-spot"), warning("i-not-ours"))
    expected = [Notice("i-spot", SENT, SENT + 120)]
    assert aws.cloud.read_notices() == expected
    aws.queue_holds()  # The message is hidden for now, and not deleted.
    assert aws.cloud.read_notices() == expected
    aws.has(HOME, ("i-spot", "shutting-down", "spot"))
    aws.cloud.list_servers()
    aws.queue_holds()
    assert aws.cloud.read_notices() == []


def test_a_restarted_autopilot_knows_its_servers_before_the_first_notice(aws: Aws) -> None:
    aws.has(HOME, SPOT)
    aws.queue_holds(warning("i-spot"))
    assert [notice.server_id for notice in aws.cloud.read_notices()] == ["i-spot"]


def test_old_and_strange_messages_are_deleted(aws: Aws) -> None:
    aws.now += 120
    aws.has(HOME)
    aws.queue_holds(warning("i-old"), "not json", "[]")
    for n in range(3):
        aws.sqs.add_response("delete_message", {}, {"QueueUrl": QUEUE, "ReceiptHandle": f"r{n}"})
    assert aws.cloud.read_notices() == []


def test_the_spot_price_is_asked_once(aws: Aws) -> None:
    history = {"SpotPriceHistory": [{"SpotPrice": "0.008100"}, {"SpotPrice": "0.007900"}]}
    wanted = {
        "InstanceTypes": ["t3.small"],
        "ProductDescriptions": ["Linux/UNIX"],
        "StartTime": ANY,
    }
    aws.ec2.add_response("describe_spot_price_history", history, wanted)
    assert aws.cloud.prices() == aws.cloud.prices() == {Pool.SPOT: 8100, Pool.ON_DEMAND: 22400}


def test_destroy(aws: Aws) -> None:
    aws.ec2.add_response("terminate_instances", {}, {"InstanceIds": ["i-1"]})
    aws.cloud.destroy_server("i-1")
    aws.ec2.add_client_error("terminate_instances", "UnauthorizedOperation")
    with pytest.raises(CloudError, match="UnauthorizedOperation"):
        aws.cloud.destroy_server("i-not-ours")


def test_no_answer_from_aws() -> None:
    class Silent:
        def describe_instances(self, **_: Any) -> None:
            raise EndpointConnectionError(endpoint_url="https://ec2")

    with pytest.raises(CloudUnreachable):
        AwsCloud(Silent(), None, "lt-1", QUEUE).list_servers()


@pytest.fixture
def real_lab(aws: Aws, monkeypatch: pytest.MonkeyPatch) -> AwsLab:
    monkeypatch.setattr("ninelives.experiment.aws_lab.connect_kube", lambda _: None)

    class Session:
        def client(self, name: str) -> Any:
            return aws.clients[name]

    places = {"template": "lt-1", "queue": QUEUE, "interruption": "EXT1", "address": "192.0.2.1"}
    lab = AwsLab(places, Session())
    monkeypatch.setattr(lab, "sleep", lambda _: None)
    return lab


TAG = {"Resources": ["i-spot"], "Tags": [{"Key": "victim", "Value": "yes"}]}


def experiment(status: str, **action: Any) -> dict[str, Any]:
    actions = {"interrupt": action}
    return {"experiment": {"id": "EXP1", "state": {"status": status}, "actions": actions}}


def start(aws: Aws) -> None:
    wanted = {"experimentTemplateId": "EXT1", "tags": {"project": "ninelives"}}
    aws.ec2.add_response("create_tags", {}, TAG)
    aws.fis.add_response("start_experiment", experiment("initiating"), wanted)


def test_a_real_interruption(aws: Aws, real_lab: AwsLab) -> None:
    start(aws)
    began = datetime(2027, 1, 1, 10, 0, tzinfo=UTC)
    for answer in (
        experiment("initiating", state={"status": "pending"}),
        experiment("running", state={"status": "running"}, startTime=began),
    ):
        aws.fis.add_response("get_experiment", answer, {"id": "EXP1"})
    assert real_lab.kill("i-spot", 120) == SENT


def test_a_failed_interruption_leaves_no_tag_behind(aws: Aws, real_lab: AwsLab) -> None:
    start(aws)
    failed = experiment("failed", state={"status": "failed"})
    aws.fis.add_response("get_experiment", failed, {"id": "EXP1"})
    aws.ec2.add_response("delete_tags", {}, TAG)
    with pytest.raises(CloudError, match="No interruption"):
        real_lab.kill("i-spot", 120)


def test_dead_servers_are_remembered(aws: Aws, real_lab: AwsLab) -> None:
    for names in (["i-1"], ["i-2"]):  # AWS has forgotten i-1 by the second look.
        found = {"Reservations": [{"Instances": [{"InstanceId": name} for name in names]}]}
        aws.ec2.add_response("describe_instances", found)
    assert (real_lab.kills(), real_lab.kills()) == (1, 2)


def test_the_aws_report() -> None:
    laptop = [Run(1, True, True, 1, 0.0, "k3d", 8501, 0, 8.0, 38.0)]
    runs = [
        Run(1, True, True, 1, 0.0, "i-1", 13000, 2, 20.0, 90.0),
        Run(2, True, True, 1, 0.0, "i-2", 13000, 0, 30.0, None),
        Run(3, True, True, 1, 0.0, problem="the lab did not settle"),
    ]
    text = as_aws_markdown(runs, 5, laptop)
    assert "**Not finished: 2 of 5 interruptions are done.**" in text
    assert "| Notice time | 30 s | 120 s |" in text
    assert "| Failed requests | 0 of 8,501 | 2 of 26,000 |" in text
    assert "| Drain time: median, worst | 8.0 s, 8.0 s | 25.0 s, 30.0 s |" in text
    assert "90.0 s, 90.0 s (not within the run: 1)" in text
    assert "| 1 | i-1 | 2 of 13,000 | 20.0 s | 90.0 s |" in text
    assert "- Run 3: the lab did not settle" in text
