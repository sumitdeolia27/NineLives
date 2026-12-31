from pathlib import Path

import pytest

from ninelives.config import Settings, load_settings


def test_the_settings_file_holds_the_defaults() -> None:
    assert load_settings(Path(__file__).parents[1] / "ninelives.toml") == Settings()


@pytest.mark.parametrize("line", ["notice_second = 5", "notice_seconds = -1", "spot_servers = '3'"])
def test_bad_settings_are_refused(tmp_path: Path, line: str) -> None:
    path = tmp_path / "ninelives.toml"
    path.write_text(line, encoding="utf-8")
    with pytest.raises(ValueError, match=line.split()[0]):
        load_settings(path)
