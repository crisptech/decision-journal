import tomllib
from pathlib import Path

import journal

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_the_package_version_matches_pyproject():
    """pyproject.toml is what packaging reads; journal.__version__ is what --version prints. Keep them equal."""
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as handle:
        project = tomllib.load(handle)
    assert journal.__version__ == project["project"]["version"]
