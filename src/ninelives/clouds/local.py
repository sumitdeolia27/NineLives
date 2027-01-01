"""The laptop's cloud: talks to the fake cloud service over HTTP."""

from typing import Any

import httpx2

from ninelives.clouds.base import (
    CloudError,
    CloudUnreachable,
    Notice,
    Pool,
    Server,
    SpotUnavailable,
)
from ninelives.config import FAKE_CLOUD_URL, TOKEN_FILE


class LocalCloud:
    def __init__(self, client: httpx2.Client) -> None:
        self._client = client

    @classmethod
    def connect(cls) -> "LocalCloud":
        try:
            token = TOKEN_FILE.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            raise CloudUnreachable(
                "The fake cloud has no token yet. Run 'make up' first."
            ) from None
        headers = {"Authorization": f"Bearer {token}"}
        # trust_env=False: never send the token through a proxy.
        return cls(httpx2.Client(base_url=FAKE_CLOUD_URL, headers=headers, trust_env=False))

    def list_servers(self) -> list[Server]:
        return [
            Server(id=s["id"], pool=Pool(s["pool"]), pending=s["pending"])
            for s in self._call("GET", "/servers")
        ]

    def read_notices(self) -> list[Notice]:
        return [Notice(**notice) for notice in self._call("GET", "/notices")]

    def spot_available(self) -> bool:
        return bool(self._call("GET", "/market")["spot"])

    def prices(self) -> dict[Pool, int]:
        return {Pool(pool): price for pool, price in self._call("GET", "/prices").items()}

    def create_server(self, pool: Pool) -> str:
        return str(self._call("POST", "/servers", {"pool": pool})["id"])

    def destroy_server(self, server_id: str) -> None:
        self._call("DELETE", f"/servers/{server_id}")

    def kill(
        self, server_id: str, notice: bool = True, notice_seconds: int | None = None
    ) -> Notice | None:
        """Only the fake cloud has this: play the part of AWS taking a server back."""
        order = {"server_id": server_id, "notice": notice, "notice_seconds": notice_seconds}
        sent = self._call("POST", "/kill", order)
        return Notice(**sent) if sent else None

    def kills(self) -> int:
        """How many servers were killed since the fake cloud started."""
        return int(self._call("GET", "/kills"))

    def set_spot(self, available: bool) -> None:
        """Only the fake cloud has this: pretend that Spot has run out, or is back."""
        self._call("PUT", "/market", {"spot": available})

    def set_auto_replace(self, on: bool) -> None:
        """Let the fake cloud replace dead servers itself, or leave it to the autopilot."""
        self._call("PUT", "/auto-replace", {"on": on})

    def auto_replace(self) -> bool:
        return bool(self._call("GET", "/auto-replace")["on"])

    def stop(self) -> None:
        self._call("POST", "/stop")

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            response = self._client.request(method, path, json=body)
        except httpx2.TransportError as error:
            raise CloudUnreachable(f"The fake cloud does not answer: {error}") from error
        if response.is_success:
            return response.json()
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError, TypeError):
            detail = response.text
        kind = SpotUnavailable if response.status_code == 503 else CloudError
        raise kind(str(detail))
