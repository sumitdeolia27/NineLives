"""Run the fake cloud: python -m ninelives.fakecloud start | stop | serve"""

import argparse
import logging
import secrets
import socket
import subprocess
import sys
import threading
import time

import uvicorn

from ninelives.clouds import CloudError, CloudUnreachable
from ninelives.clouds.local import LocalCloud
from ninelives.config import FAKE_CLOUD_PORT, STATE_DIR, TOKEN_FILE, load_settings
from ninelives.fakecloud.api import create_app
from ninelives.fakecloud.cloud import FakeCloud
from ninelives.fakecloud.machines import K3dMachines

LOG_FILE = STATE_DIR / "fakecloud.log"
TICK_SECONDS = 0.5
log = logging.getLogger(__name__)


def listen(cluster_ip: str | None, port: int = FAKE_CLOUD_PORT) -> list[socket.socket]:
    """Listen on 127.0.0.1, and on the address that the cluster uses to reach this machine.

    Docker Desktop passes the cluster's calls on to 127.0.0.1, so there the second address belongs
    to Docker and not to this machine. On Linux it is Docker's own network, which nobody outside
    this machine can reach.
    """
    sockets = [socket.create_server(("127.0.0.1", port))]
    if cluster_ip:
        try:
            sockets.append(socket.create_server((cluster_ip, sockets[0].getsockname()[1])))
        except OSError as error:
            log.info("not listening on %s: %s", cluster_ip, error)
    return sockets


def serve(cluster_ip: str | None) -> None:
    """Run in this terminal until stopped."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    cloud = FakeCloud(K3dMachines(), load_settings(), time.time)
    stopping = threading.Event()

    def on_stop() -> None:
        cloud.stop()
        stopping.set()

    def loop() -> None:
        while not stopping.wait(TICK_SECONDS):
            try:
                cloud.tick()
            except CloudError as error:
                log.error("%s", error)
        while cloud.busy:  # Let a half-made server finish, or nobody would delete it.
            time.sleep(TICK_SECONDS)
        server.should_exit = True

    app = create_app(cloud, TOKEN_FILE.read_text(encoding="utf-8").strip(), on_stop)
    server = uvicorn.Server(uvicorn.Config(app, access_log=False))
    threading.Thread(target=loop, daemon=True).start()
    server.run(sockets=listen(cluster_ip))
    cloud.stop()


def start(cluster_ip: str | None) -> None:
    """Make a new token and run the service in the background."""
    STATE_DIR.mkdir(exist_ok=True)
    TOKEN_FILE.touch(mode=0o600)
    TOKEN_FILE.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    command = [sys.executable, "-m", "ninelives.fakecloud", "serve"]
    if cluster_ip:
        command += ["--cluster-ip", cluster_ip]
    with LOG_FILE.open("w", encoding="utf-8") as out:
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=out, stderr=out, creationflags=flags
            )
        else:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True
            )
    for _ in range(60):
        if process.poll() is not None:
            break
        try:
            LocalCloud.connect().list_servers()
            return
        except CloudError:
            time.sleep(0.5)
    process.kill()
    sys.exit(f"The fake cloud did not start. See {LOG_FILE}")


def stop() -> None:
    """Stop the service and wait until it is gone. Fine if it is not running."""
    try:
        cloud = LocalCloud.connect()
        cloud.stop()
        for _ in range(360):
            time.sleep(0.5)
            cloud.list_servers()
    except CloudUnreachable:
        print("The fake cloud is stopped")
        return
    sys.exit("The fake cloud did not stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="ninelives.fakecloud")
    parser.add_argument("command", choices=["start", "stop", "serve"])
    parser.add_argument("--cluster-ip", help="how the cluster reaches this machine")
    args = parser.parse_args()
    if args.command == "stop":
        stop()
    else:
        {"start": start, "serve": serve}[args.command](args.cluster_ip)
