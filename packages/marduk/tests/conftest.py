"""Shared fixtures.

marduk.v1 keeps three pieces of process-wide state: the jet registry,
the switch that turns jets on and off, and the evaluation strategy.  Every
test starts with no jets, jets switched on, and evaluation by name, and
whatever it changes is put back afterwards, so no test sees another's
jets whatever order they run in.
"""

import pytest

from marduk.v1 import core, jets


@pytest.fixture(autouse=True)
def _v1_state():
    registry = dict(jets._REGISTRY)
    enabled = jets.jets_enabled()
    memoize = core.memoize_enabled()
    jets.clear_jets()
    jets.set_jets(True)
    core.set_memoize(False)
    yield
    jets._REGISTRY.clear()
    jets._REGISTRY.update(registry)
    jets.set_jets(enabled)
    core.set_memoize(memoize)
