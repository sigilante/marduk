"""The v1 intrinsic laws agree with Reaver's ``op 66`` definitions,
except where planchez's meaning wins: ``Div`` and ``Mod`` by 0
(``test_division_by_zero``).

Every intrinsic is run through the spec path (no native code) on small
inputs, by name and by need, and compared with a Python model of
Reaver's definition from ``Plan.hs``.
"""

import itertools

import pytest

from marduk import v1
from marduk.v1 import PlanCrash, apply, core, data, deref, law, pin, Node, CLO
from marduk.v1.intrinsics import INTRINSICS, ARITY


@pytest.fixture(autouse=True, params=[False, True], ids=["by-name", "by-need"])
def strategy(request):
    v1.set_memoize(request.param)
    yield request.param
    v1.set_memoize(False)


SMALL = range(0, 7)


def run(name, *args):
    return deref(apply(INTRINSICS[name], list(args)))


MODEL = {
    "Dec": lambda x: max(x - 1, 0),
    "Add": lambda x, y: x + y,
    "Sub": lambda x, y: max(x - y, 0),
    "Mul": lambda x, y: x * y,
    "Eq": lambda x, y: int(x == y),
    "Cmp": lambda x, y: 0 if x < y else (1 if x == y else 2),
    "Bex": lambda n: 2 ** n,
    "Lsh": lambda x, n: x << n,
    "Rsh": lambda x, n: x >> n,
}


@pytest.mark.parametrize("name", sorted(MODEL))
def test_arithmetic_matches_reaver(name):
    f = MODEL[name]
    for args in itertools.product(SMALL, repeat=ARITY[name]):
        assert run(name, *args) == f(*args), (name, args)


@pytest.mark.parametrize("name", ["Div", "Mod"])
def test_division_matches_reaver(name):
    f = (lambda x, y: x // y) if name == "Div" else (lambda x, y: x % y)
    for x, y in itertools.product(SMALL, range(1, 7)):
        assert run(name, x, y) == f(x, y), (name, x, y)


def test_division_by_zero():
    # planchez's Div gives 0; Mod a 0 = a - (a / 0) * 0 = a
    assert run("Div", 5, 0) == 0
    assert run("Mod", 5, 0) == 5


def _samples():
    lw = law(2, 0, 1)
    return {
        "nat0": 0, "nat5": 5, "pin": pin(3), "law": lw,
        "clo1": data(4, 7), "clo3": data(4, 7, 8, 9),
        "partial": apply(lw, [1]),
    }


@pytest.mark.parametrize("name", ["Add", "Sub", "Mul", "Eq", "Cmp", "Dec"])
def test_non_naturals_count_as_zero(name):
    for v in _samples().values():
        if isinstance(v, int):
            continue
        args = [v] * ARITY[name]
        assert run(name, *args) == MODEL[name](*([0] * ARITY[name]))


def test_type_and_predicates():
    s = _samples()
    expect_type = {"nat0": 0, "nat5": 0, "pin": 1, "law": 2,
                   "clo1": 3, "clo3": 3, "partial": 3}
    for k, v in s.items():
        t = expect_type[k]
        assert run("Type", v) == t, k
        assert run("IsNat", v) == int(t == 0), k
        assert run("IsPin", v) == int(t == 1), k
        assert run("IsLaw", v) == int(t == 2), k
        assert run("IsApp", v) == int(t == 3), k


def test_hd():
    s = _samples()
    assert run("Hd", s["clo3"]) == 4
    assert run("Hd", s["clo1"]) == 4
    assert run("Hd", 5) == 5
    assert run("Hd", s["pin"]) is deref(s["pin"])
    assert run("Hd", s["partial"]) is deref(s["law"])


def test_sz():
    s = _samples()
    assert run("Sz", s["clo3"]) == 3
    assert run("Sz", s["clo1"]) == 1
    assert run("Sz", s["partial"]) == 1
    assert run("Sz", 5) == 0
    assert run("Sz", s["pin"]) == 0


def test_unpin():
    s = _samples()
    assert run("Unpin", s["pin"]) == 3
    assert run("Unpin", 5) == 0
    assert run("Unpin", s["law"]) == 0


def test_seq_returns_second():
    for v in _samples().values():
        assert run("Seq", v, 42) == 42


def test_seq_evaluates_first():
    crash = pin(law(1, 0, data(3, 0)))
    # Seq's first argument is a thunk that crashes when evaluated:
    # (Crash 0), built inside a law body.
    from marduk.v1.intrinsics import call, q
    f = pin(law(1, 0, call(q(INTRINSICS["Seq"]), call(q(crash), q(0)), 1)))
    with pytest.raises(PlanCrash):
        apply(f, [1])


def test_intrinsics_are_pinned_laws_of_the_right_arity():
    for name, v in INTRINSICS.items():
        assert v.k == v1.PIN and deref(v.x).k == v1.LAW
        assert v1.arity(v) == ARITY[name], name


def test_laws_run_without_native_code():
    assert core._JETS == {}
