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


def test_jets_fire_on_planchez_laws(strategy):
    # jets.plan builds its own Add, Sub, Mul, Div and Equal; the jets must
    # match them by name and arity, or the jets run above tests nothing.
    jets.install_intrinsic_jets()
    counts = {}
    for key, fn in list(jets._REGISTRY.items()):
        def counted(*xs, fn=fn, key=key):
            counts[key] = counts.get(key, 0) + 1
            return fn(*xs)
        jets.register_jet(key[0], key[1], counted)
    r = notation.run_program(str(HERE / "jets.plan"))
    assert r.failures == [] and r.passed > 0
    for name in ("Add", "Sub", "Mul", "Div", "Equal"):
        assert counts.get(jets._key(name, 2), 0) > 0, name


# Review findings (December 2026): the notation against planchez's
# printed results, and failures outside a command's result.

def test_closure_heads_flatten_all_the_way():
    r = notation.run_text("p={2 0 1}\nx=p[1]\ny=x[2]\nE[(y 3)]==>1[3]")
    assert r.ok, r.lines


def test_short_calls_print_as_closures_as_planchez_does():
    r = notation.run_text('g={2 "g" 1}\nh={1 "h" (0 (0 (0 0) 1) (0 (0 g) 1))}\n'
                          'E[(h 5)]==>[5 {2 "g" 1}[5]]')
    assert r.ok, r.lines


def test_too_deep_to_print_is_too_deep():
    v = 0
    for _ in range(60_000):
        v = core._clo(0, [v])
    with pytest.raises(core.PlanTooDeep):
        notation.show_value(v)


def test_too_deep_to_read_stops_the_run():
    assert notation.run_text("x=" + "[" * 60_000 + "0" + "]" * 60_000).stopped == "toodeep"


def test_a_definition_that_crashes_stops_the_run():
    r = notation.run_text("x=(#(?))\nE[0]==>0")
    assert (r.stopped, r.crashed, r.passed) == ("crash", True, 0)


def test_a_definition_that_diverges_stops_the_run():
    r = notation.run_text('force=(#{1 "Force" (2 2)})\n'
                          'c={1 "c" (1 (0 (0 0) (0 1) 2) (0 (0 force) 2))}\n'
                          'x=(#(c 0))\nE[0]==>0')
    assert (r.stopped, r.crashed, r.ok) == ("diverge", False, False)
