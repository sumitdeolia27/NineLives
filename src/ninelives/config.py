"""Settings from ninelives.toml, and where local files live."""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

# Inside the cluster these three come from the environment.
SETTINGS_FILE = Path(os.environ.get("NINELIVES_SETTINGS_FILE", "ninelives.toml"))
STATE_DIR = Path(".ninelives")
TOKEN_FILE = Path(os.environ.get("NINELIVES_TOKEN_FILE", STATE_DIR / "token"))
FAKE_CLOUD_PORT = 8090
FAKE_CLOUD_URL = os.environ.get("NINELIVES_CLOUD_URL", f"http://127.0.0.1:{FAKE_CLOUD_PORT}")


@dataclass(frozen=True)
class Settings:
    spot_servers: int = 3
    on_demand_floor: int = 1
    notice_seconds: int = 120
    force_before_seconds: int = 10
    spot_wait_seconds: int = 10
    spot_return_seconds: int = 300

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a whole number, 0 or more")


def load_settings(path: Path = SETTINGS_FILE) -> Settings:
    values = tomllib.loads(path.read_text(encoding="utf-8"))
    unknown = values.keys() - Settings.__dataclass_fields__.keys()
    if unknown:
        raise ValueError(f"Unknown settings in {path}: {', '.join(sorted(unknown))}")
    return Settings(**values)
