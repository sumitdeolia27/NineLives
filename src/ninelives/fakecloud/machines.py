"""Real servers on the laptop: k3d nodes, which are Docker containers."""

import subprocess
from typing import Protocol

from ninelives.clouds import CloudError, Pool

CLUSTER = "ninelives"
CONTROL_PLANE = f"k3d-{CLUSTER}-server-0"
TAG = "project=ninelives"


class Machines(Protocol):
    def list(self) -> dict[str, Pool]:
        """Every NineLives server that is running, with its pool."""
        ...

    def create(self, name: str, pool: Pool) -> None:
        """Add a server and return once it has started."""
        ...

    def destroy(self, name: str) -> None:
        """Take a server away at once, like pulling the plug."""
        ...


class K3dMachines:
    def list(self) -> dict[str, Pool]:
        # The tag filter is what keeps NineLives away from every other container.
        out = _run(
            *("docker", "ps", "--filter", f"label={TAG}"),
            *("--filter", f"label=k3d.cluster={CLUSTER}"),
            *("--format", '{{.Names}} {{.Label "pool"}}'),
        )
        return {name: Pool(pool) for name, pool in (line.split() for line in out.splitlines())}

    def create(self, name: str, pool: Pool) -> None:
        # k3d calls the container, and so the Kubernetes node, k3d-<short name>-0.
        short_name = name.removeprefix("k3d-").removesuffix("-0")
        _run(
            *("k3d", "node", "create", short_name, "--cluster", CLUSTER, "--role", "agent"),
            *("--k3s-node-label", f"pool={pool}", "--k3s-node-label", TAG),
            *("--runtime-label", f"pool={pool}", "--runtime-label", TAG),
            *("--timeout", "120s"),
        )

    def destroy(self, name: str) -> None:
        _run("docker", "rm", "--force", "--volumes", name)


def _run(*command: str) -> str:
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise CloudError(f"{command[0]} failed: {error}") from error
    if done.returncode != 0:
        raise CloudError(f"{' '.join(command[:3])} failed: {done.stderr.strip()[-500:]}")
    return done.stdout
