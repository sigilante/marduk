"""Failure handling, limits and native code in marduk.v1.

Most of these pin defects found when the evaluator was reviewed.
"""

import itertools
import sys

import pytest

from marduk import v1
from marduk.v1 import (
    Node, PlanCrash, PlanDiverge, PlanTooDeep, THK, MEMO,
    apply, arity, data, deref, eval_, law, norm, pin, primop,
)
from marduk.v1 import core, jets
from marduk.v1.intrinsics import ARITY, INTRINSICS, call, lets, memo, q

INC, ELIM = primop(3), primop(4)


@pytest.fixture(autouse=True)
def clean():
    yield
    v1.set_memoize(False)
    v1.set_max_depth(200_000)
    jets.clear_jets()
    jets.set_jets(True)


def named(arity, name, body):
    return pin(law(arity, int.from_bytes(name.encode(), "little"), body))


@pytest.fixture(params=[False, True], ids=["by-name", "by-need"])
def both(request):
    v1.set_memoize(request.param)


def test_outcomes_are_unrelated_classes():
    assert not issubclass(PlanDiverge, PlanCrash)
    assert not issubclass(PlanTooDeep, PlanCrash)


def test_failed_memo_can_be_retried(both):
    state = {"fail": True}
    p = named(1, "Flaky", 1)

    def flaky(x):
        if state["fail"]:
            raise KeyboardInterrupt
        return 7

    jets.register_jet("Flaky", 1, flaky)
    try:
        m = Node(MEMO, Node(THK, p, 0))
        with pytest.raises(KeyboardInterrupt):
            eval_(m)
        state["fail"] = False
        assert eval_(m) == 7
    finally:
        jets.unregister_jet("Flaky", 1)


def count_up():      # F n = inc (F (n-1)), not a tail call
    step = law(2, 0, call(q(INC), call(1, 2)))
    z = q(0)
    return law(1, 0, call(q(ELIM), z, z, z, z, z, call(q(step), 0), 1))


def test_stack_exhaustion_is_plan_too_deep(both):
    f = count_up()
    for run in (lambda: apply(f, [10**6]),
                lambda: eval_(Node(THK, f, 10**6)),
                lambda: pin(Node(THK, f, 10**6))):
        with pytest.raises(PlanTooDeep):
            run()


def test_recursion_limit_is_restored():
    before = sys.getrecursionlimit()
    with pytest.raises(PlanTooDeep):
        apply(count_up(), [10**6])
    assert sys.getrecursionlimit() == before


def test_norm_of_deep_data_does_not_use_python_stack():
    v = 0
    for _ in range(50_000):
        v = data(0, v)
    assert deref(norm(v)).forced


def test_norm_depth_limit():
    v1.set_max_depth(10)
    v = 0
    for _ in range(11):
        v = data(0, v)
    with pytest.raises(PlanTooDeep):
        norm(v)


def test_norm_of_shared_acyclic_data_is_fine(both):
    s = data(4, 1)
    assert norm(data(0, s, s, data(0, s)))


def test_norm_of_memo_cycle_diverges_even_by_name():
    f = law(1, 0, lets(memo(call(q(0), q(1), 2)), 2))
    with pytest.raises(PlanDiverge):
        norm(apply(f, [0]))


def test_by_need_may_crash_where_the_rules_never_finish():
    # The documented difference between the strategies.
    last = law(2, 0, 2)
    first = law(1, 0, call(q(ELIM), q(0), q(0), q(0), q(last), q(0), q(0), 1))
    k = law(1, 0, call(q(0), memo(call(q(first), 1))))
    f = law(1, 0, lets(call(q(k), 2), call(q(first), 2)))
    with pytest.raises(PlanTooDeep):
        apply(f, [0])
    v1.set_memoize(True)
    with pytest.raises(PlanCrash):
        apply(f, [0])


def test_let_aliases(both):
    assert apply(law(1, 0, lets(3, q(5), 2)), [0]) == 5     # a = b; b = 5
    with pytest.raises(PlanCrash):
        apply(law(1, 0, lets(3, 2, 2)), [0])                # a = b; b = a
    assert apply(law(1, 0, lets(3, 2, 1)), [7]) == 7        # unused, no harm


def test_pinned_head_is_variable_zero(both):
    p = pin(law(1, 0, 0))
    assert deref(apply(p, [1])) is p


def test_primop_and_reserved_forms_with_two_args_are_constants(both):
    for tag in (2, 3):
        assert deref(apply(law(1, 0, data(tag, 8, 9)), [0])).x == tag


def test_memo_by_name_evaluates_once(monkeypatch):
    n = {"calls": 0}
    p = named(1, "Counted", 1)

    def counted(x):
        n["calls"] += 1
        return 2

    jets.register_jet("Counted", 1, counted)
    use = call(q(INTRINSICS["Add"]), 2, 2)
    try:
        assert apply(law(1, 0, lets(memo(call(q(p), 1)), use)), [0]) == 4
        assert n["calls"] == 1
        n["calls"] = 0
        assert apply(law(1, 0, lets(call(q(p), 1), use)), [0]) == 4
        assert n["calls"] == 2
    finally:
        jets.unregister_jet("Counted", 1)


@pytest.mark.parametrize("bad", [True, None, 1.5, "x"])
def test_host_values_are_checked(bad):
    for make in (lambda: pin(bad), lambda: law(bad, 0, 0), lambda: data(0, bad),
                 lambda: apply(INC, [bad]), lambda: eval_(bad), lambda: norm(bad)):
        with pytest.raises(TypeError):
            make()


def test_negative_naturals_are_rejected():
    for make in (lambda: law(-1, 0, 0), lambda: data(-1, 1), lambda: data(0, -5),
                 lambda: apply(INC, [-1])):
        with pytest.raises(ValueError):
            make()


# --- native code agrees with the laws, including how they fail -------------

def outcome(p, args):
    try:
        return ("value", deref(norm(apply(p, args))))
    except PlanCrash as e:
        # Whether it was the hole that crashed, so the "hole" and "crash"
        # arguments still show the order they were evaluated in.
        return ("crash", "hole" if "hole" in str(e) else "other")
    except PlanDiverge:
        return ("diverge",)


def arguments():
    crash = law(1, 0, data(3, 0))
    alias_loop = law(1, 0, lets(2, 2))  # a hole: crashes when forced
    two = law(2, 0, 1)
    return {
        "0": lambda: 0, "1": lambda: 1, "5": lambda: 5,
        "pin": lambda: pin(3), "law": lambda: two,
        "closure": lambda: data(4, 7, 8), "partial": lambda: apply(two, [1]),
        "thunk": lambda: Node(THK, INC, 2),
        "crash": lambda: Node(THK, crash, 0),
        "hole": lambda: Node(THK, alias_loop, 0),
    }


@pytest.mark.parametrize("name", sorted(INTRINSICS))
def test_jet_matches_law(name, both):
    jets.install_intrinsic_jets()
    p = INTRINSICS[name]
    for combo in itertools.product(arguments().items(), repeat=ARITY[name]):
        args = lambda: [mk() for _, mk in combo]
        jets.set_jets(False)
        slow = outcome(p, args())
        jets.set_jets(True)
        fast = outcome(p, args())
        assert repr(slow) == repr(fast), (name, [k for k, _ in combo])


def test_jets_handle_large_numbers():
    jets.install_intrinsic_jets()
    assert apply(INTRINSICS["Mul"], [2**200, 3**100]) == 2**200 * 3**100


def test_jets_match_name_and_arity_of_pinned_laws_only(both):
    jets.register_jet("Twice", 1, lambda x: 2 * core.nat(core._eval(x)))
    body = 1                                  # the law itself returns x
    assert apply(named(1, "Twice", body), [5]) == 10           # pinned
    assert apply(named(1, "Twice", body), [5]) == 10           # rebuilt
    assert apply(pin(named(1, "Twice", body)), [5]) == 10      # pin of pin
    raw = law(1, int.from_bytes(b"Twice", "little"), body)
    assert apply(raw, [5]) == 5                                # not pinned
    assert apply(named(2, "Twice", 1), [5, 6]) == 5            # other arity
    assert apply(named(1, "Thrice", body), [5]) == 5           # other name
    jets.set_jets(False)
    assert apply(named(1, "Twice", body), [5]) == 5


# Review findings (December 2026).

def test_huge_shifts_stop_as_too_deep():
    jets.install_intrinsic_jets()
    with pytest.raises(PlanTooDeep):
        apply(INTRINSICS["Bex"], [1 << 70])
    with pytest.raises(PlanTooDeep):
        apply(INTRINSICS["Lsh"], [1, 1 << 62])


def test_deep_jet_chain_is_too_deep_or_a_value():
    # On 3.11 this overflowed the C stack and killed the process.
    jets.install_intrinsic_jets()
    v = 0
    for _ in range(10_000):
        v = Node(core.THK, Node(core.THK, INTRINSICS["Add"], v), 1)
    try:
        assert eval_(v) == 10_000
    except PlanTooDeep:
        assert sys.version_info < (3, 12)


def test_primop_name_must_be_a_natural():
    with pytest.raises(ValueError):
        primop(3, -1)


def test_law_primop_normalises_a_then_m_then_b(both):
    # op 1 is Law (norm a) (norm m) (norm b): when one part crashes and
    # another never finishes, the earlier part decides the outcome.
    law_op = primop(1)
    cyc = Node(core.CLO, 0, (None,))
    cyc.y = (cyc,)                          # [[[...]]]: norm never finishes
    with pytest.raises(PlanCrash):
        apply(law_op, [Node(core.HOLE), cyc, 0])
    with pytest.raises(PlanDiverge):
        apply(law_op, [1, cyc, Node(core.HOLE)])
    with pytest.raises(PlanCrash):
        apply(law_op, [1, Node(core.HOLE), cyc])
