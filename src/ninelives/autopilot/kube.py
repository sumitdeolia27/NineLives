"""The few Kubernetes calls the autopilot needs, and no more."""

import ssl
from collections.abc import Generator
from pathlib import Path
from typing import Any

import httpx2

from ninelives.autopilot.planner import Market, Node, Pod

# On the On-Demand node: "available <time>" or "out <time>".
MARKET_NOTE = "ninelives/spot-market"
ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")


class KubeError(Exception):
    pass


class AccountToken(httpx2.Auth):
    def auth_flow(
        self, request: httpx2.Request
    ) -> Generator[httpx2.Request, httpx2.Response, None]:
        # Kubernetes renews the token in this file, so read it every time.
        token = (ACCOUNT / "token").read_text(encoding="utf-8")
        request.headers["Authorization"] = f"Bearer {token}"
        yield request


class Kube:
    def __init__(self, client: httpx2.Client, namespace: str) -> None:
        self._client = client
        self._pods = f"/api/v1/namespaces/{namespace}/pods"

    @classmethod
    def in_cluster(cls, host: str, port: str, namespace: str) -> "Kube":
        trust = ssl.create_default_context(cafile=str(ACCOUNT / "ca.crt"))
        url = f"https://{host}:{port}"
        client = httpx2.Client(base_url=url, verify=trust, auth=AccountToken(), trust_env=False)
        return cls(client, namespace)

    def nodes(self) -> list[Node]:
        found = self._call("GET", "/api/v1/nodes", params={"labelSelector": "project=ninelives"})
        return [
            Node(
                name=item["metadata"]["name"],
                ready=_is_ready(item),
                blocked=item["spec"].get("unschedulable", False),
                home="node-role.kubernetes.io/control-plane" in item["metadata"].get("labels", {}),
            )
            for item in found["items"]
        ]

    def read_market(self) -> Market | None:
        selector = {"labelSelector": "node-role.kubernetes.io/control-plane"}
        for item in self._call("GET", "/api/v1/nodes", params=selector)["items"]:
            word, _, since = (
                item["metadata"].get("annotations", {}).get(MARKET_NOTE, "").partition(" ")
            )
            if word in ("available", "out"):
                return Market(word == "available", float(since))
        return None

    def write_market(self, node: str, market: Market) -> None:
        note = f"{'available' if market.available else 'out'} {market.since}"
        self._patch_node(node, {"metadata": {"annotations": {MARKET_NOTE: note}}})

    def pods(self) -> list[Pod]:
        return [
            Pod(
                name=item["metadata"]["name"],
                node=item["spec"].get("nodeName"),
                app=item["metadata"].get("labels", {}).get("app") == "app",
                ready=_is_ready(item),
                stopping_grace=item["metadata"].get("deletionGracePeriodSeconds")
                if "deletionTimestamp" in item["metadata"]
                else None,
            )
            for item in self._call("GET", self._pods)["items"]
            if item["status"].get("phase") not in ("Succeeded", "Failed")
        ]

    def block(self, node: str) -> None:
        self._patch_node(node, {"spec": {"unschedulable": True}})

    def _patch_node(self, node: str, change: dict[str, Any]) -> None:
        self._call(
            "PATCH",
            f"/api/v1/nodes/{node}",
            json=change,
            headers={"Content-Type": "application/merge-patch+json"},
        )

    def remove_node(self, node: str) -> None:
        self._call("DELETE", f"/api/v1/nodes/{node}")

    def evict(self, pod: str) -> bool:
        """False if the disruption budget says: not now."""
        body = {"apiVersion": "policy/v1", "kind": "Eviction", "metadata": {"name": pod}}
        return self._call("POST", f"{self._pods}/{pod}/eviction", json=body) is not None

    def delete_pod(self, pod: str, grace_seconds: int) -> None:
        self._call("DELETE", f"{self._pods}/{pod}", params={"gracePeriodSeconds": grace_seconds})

    def _call(self, method: str, path: str, **options: Any) -> Any:
        try:
            response = self._client.request(method, path, **options)
        except httpx2.TransportError as error:
            raise KubeError(f"Kubernetes does not answer: {error}") from error
        if response.is_success:
            return response.json()
        if response.status_code == 404 and method != "GET":
            return {}  # Already gone, which is what we wanted.
        if response.status_code == 429:
            return None
        raise KubeError(f"{method} {path}: {response.status_code} {response.text[:300]}")


def _is_ready(item: dict[str, Any]) -> bool:
    conditions = item["status"].get("conditions", [])
    return any(c["type"] == "Ready" and c["status"] == "True" for c in conditions)
