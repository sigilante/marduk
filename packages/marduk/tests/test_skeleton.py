"""Sanity check that the Marduk package imports and exposes its core surface."""

import re
from pathlib import Path

import marduk


def test_version_matches_pyproject():
    toml = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    want = re.search(r'^version = "([^"]+)"', toml, re.M).group(1)
    assert marduk.__version__ == want


def test_public_api_includes_value_types_and_drivers():
    expected = {"Val", "Hol", "Nat", "Pin", "App", "Law",
                "evaluate", "force", "PlanError", "PlanLoop"}
    assert expected.issubset(set(marduk.__all__))
