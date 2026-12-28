"""The lock files are what the image and CI install, so check what is in them."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _pins(name: str) -> dict[str, str]:
    return dict(re.findall(r"^([A-Za-z0-9._-]+)(?:\[[^\]]*\])?==(\S+)", (ROOT / name).read_text(), re.MULTILINE))


@pytest.mark.parametrize("name", ["requirements.lock", "requirements-dev.lock"])
@pytest.mark.parametrize("package", ["orjson", "meteorjson"])
def test_vulnerable_json_packages_stay_out(name: str, package: str) -> None:
    assert package not in _pins(name), "regenerate the lock files with scripts/generate_lockfiles.sh"


def test_dev_lock_has_the_same_versions_as_the_image() -> None:
    image = _pins("requirements.lock")
    assert image
    assert image.items() <= _pins("requirements-dev.lock").items()
