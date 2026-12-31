from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class Pool(StrEnum):
    SPOT = "spot"
    ON_DEMAND = "on-demand"


@dataclass(frozen=True)
class Server:
    id: str  # Also the name of its Kubernetes node.
    pool: Pool
    pending: bool = False  # Ordered, but not running yet.


@dataclass(frozen=True)
class Notice:
    server_id: str
    sent_at: float  # Seconds since 1970.
    deadline: float


class CloudError(Exception):
    """The cloud refused or could not do what was asked."""


class CloudUnreachable(CloudError):
    """Nobody answered."""


class SpotUnavailable(CloudError):
    """There is no Spot server to be had right now."""


class Cloud(Protocol):
    def list_servers(self) -> list[Server]: ...

    def read_notices(self) -> list[Notice]: ...

    def spot_available(self) -> bool:
        """Can a Spot server be had right now?"""
        ...

    def prices(self) -> dict[Pool, int]:
        """What a server costs, in whole millionths of a dollar per hour."""
        ...

    def create_server(self, pool: Pool) -> str:
        """Order a server and return its id at once. It joins the cluster later."""
        ...

    def destroy_server(self, server_id: str) -> None: ...
