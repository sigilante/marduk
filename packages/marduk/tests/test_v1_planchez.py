"""Conformance: planchez's test programs, run on marduk.v1.

``rules.expected`` is ``planspec``'s output for the specification's own
test program, so it is compared line for line.  The other programs check
themselves: every command must pass.
"""

from pathlib import Path

import pytest

from marduk.v1 import core, jets, notation

HERE = Path(__file__).parent / "planchez"


@pytest.fixture(params=[False, True], ids=["by-name", "by-need"])
def strategy(request):
    core.set_memoize(request.param)
    yield request.param
    core.set_memoize(False)


@pytest.fixture(params=[False, True], ids=["no-jets", "jets"])
def jets_on(request):
    before = jets.jets_enabled()
    jets.install_intrinsic_jets()
    jets.set_jets(request.param)
    yield request.param
    jets.set_jets(before)


def test_rules_match_planspec_output(strategy, jets_on):
    got = notation.run_program(str(HERE / "rules.plan"))
    want = (HERE / "rules.expected").read_text(encoding="latin-1").splitlines()
    assert got.lines == want


@pytest.mark.parametrize("name", ["rules", "laziness", "jets"])
def test_program_passes(name, strategy, jets_on):
    r = notation.run_program(str(HERE / f"{name}.plan"))
    assert not r.crashed
    assert r.failures == []
    assert r.passed > 0
