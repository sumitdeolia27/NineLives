"""The ninelives command."""

import argparse
import subprocess
import sys
import time

from ninelives.clouds import CloudError
from ninelives.clouds.local import LocalCloud
from ninelives.config import STATE_DIR
from ninelives.experiment.aws_lab import run_aws_experiment
from ninelives.experiment.lab import run_experiment


def kill(cloud: LocalCloud, server: str, notice: bool) -> str:
    sent = cloud.kill(server, notice)
    if sent is None:
        return f"{server} is gone, without a notice."
    deadline = time.strftime("%H:%M:%S", time.localtime(sent.deadline))
    seconds = round(sent.deadline - sent.sent_at)
    return f"Notice sent. {server} dies in {seconds} seconds, at {deadline}."


def switch_autopilot(cloud: LocalCloud, on: bool) -> str:
    """Exactly one of the two replaces dead servers: the autopilot, or the fake cloud."""
    if on:
        cloud.set_auto_replace(False)
        _kubectl("scale", "statefulset/autopilot", "--replicas=1")
        _kubectl("rollout", "status", "statefulset/autopilot", "--timeout=120s")
        return "The autopilot is on."
    _kubectl("scale", "statefulset/autopilot", "--replicas=0")
    _kubectl("wait", "pod/autopilot-0", "--for=delete", "--timeout=60s")
    cloud.set_auto_replace(True)
    return "The autopilot is off. The cloud replaces servers only after they have died."


def _kubectl(*args: str) -> None:
    kubeconfig = str(STATE_DIR / "kubeconfig")
    command = ["kubectl", "--kubeconfig", kubeconfig, "--namespace", "ninelives", *args]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode != 0:
        raise CloudError(done.stderr.strip())


def main() -> None:
    parser = argparse.ArgumentParser(prog="ninelives")
    commands = parser.add_subparsers(dest="command", required=True)
    kill_parser = commands.add_parser("kill", help="take one Spot server away")
    kill_parser.add_argument("server", help="its name in 'kubectl get nodes'")
    kill_parser.add_argument("--no-notice", action="store_true", help="kill it without warning")
    autopilot_parser = commands.add_parser("autopilot", help="switch the autopilot on or off")
    autopilot_parser.add_argument("switch", choices=["on", "off"])
    market_parser = commands.add_parser("market", help="pretend that Spot has run out, or is back")
    market_parser.add_argument("--spot", choices=["on", "off"], required=True)
    experiment_parser = commands.add_parser("experiment", help="measure many kills, for hours")
    experiment_parser.add_argument("--runs", type=int, default=50, help="with, and as many without")
    experiment_parser.add_argument("--sudden", type=int, default=20, help="kills without a notice")
    experiment_parser.add_argument("--seed", type=int, default=2027, help="fixes the order")
    aws_parser = commands.add_parser("aws-experiment", help="real Spot interruptions, costs money")
    aws_parser.add_argument("--runs", type=int, default=5, help="about $0.20 each")
    args = parser.parse_args()
    try:
        if args.command == "aws-experiment":
            run_aws_experiment(args.runs)
            return
        cloud = LocalCloud.connect()
        if args.command == "kill":
            print(kill(cloud, args.server, notice=not args.no_notice))
        elif args.command == "market":
            cloud.set_spot(args.spot == "on")
            print(f"Spot is {args.spot}.")
        elif args.command == "experiment":
            run_experiment(cloud, switch_autopilot, args.runs, args.sudden, args.seed)
        else:
            print(switch_autopilot(cloud, on=args.switch == "on"))
    except CloudError as error:
        sys.exit(f"ninelives: {error}")
