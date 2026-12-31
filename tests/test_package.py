import tomllib
from pathlib import Path

import ninelives


def test_version_matches_pyproject() -> None:
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
    assert ninelives.__version__ == project["version"]
