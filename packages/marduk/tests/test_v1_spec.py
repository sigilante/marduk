"""Conformance tests for marduk.v1 against the PLAN v1 specification.

Each class covers one section of the spec, and each test one clause or
edge case.  Every test runs twice: by name (the spec's strategy) and with
every thunk memoized (by need).  A program that finishes must give the
same result both ways; for one that does not, the tests say which way
each strategy reports it.

Law bodies are written with these encodings, from "Instantiating a law
body": a natural below the number of variables is a variable; ``(0 x)``
is the constant ``x``; ``(0 f x ..)`` is a call; ``(1 x)`` is ``x`` by
need; at the top of a body, ``(1 d .. r)`` is a let table and ``(2 t)``
makes the law primop ``t``.
"""

import pytest

from marduk import v1
from marduk.v1 import core
from marduk.v1 import (
    Node, PlanCrash, PlanDiverge, PlanTooDeep, LAW, PIN, CLO,
    law, pin, data, apply, eval_, norm, arity, nat, deref, primop,
)

PIN_OP, LAW_OP, FORCE, INC, ELIM = (primop(t) for t in range(5))


@pytest.fixture(autouse=True, params=[False, True], ids=["by-name", "by-need"])
def strategy(request):
    v1.set_memoize(request.param)
    yield request.param
    v1.set_memoize(False)


# Body-building shorthands.
def q(x):            # (0 x): the constant x
    return data(0, x)


def call(f, *xs):    # (0 f x ..): a call
    return data(0, f, *xs)


def memo(x):         # (1 x): x by need
    return data(1, x)


def lets(*ds_and_r):  # (1 d .. r): a let table
    return data(1, *ds_and_r)


def ident():
    return law(1, 0, 1)                      # \x -> x


def const2():
    return law(2, 0, 1)                      # \x y -> x


def elim_call(c, p, l, a, z, m, o):
    return call(ELIM, c, p, l, a, z, m, o)


def is_clo(v, head=None, n=None):
    v = deref(v)
    if not (type(v) is Node and v.k == CLO):
        return False
    if head is not None and deref(v.x) is not head and deref(v.x) != head:
        return False
    return n is None or len(v.y) == n


# ---------------------------------------------------------------------------
# Helpers: nat, arity
# ---------------------------------------------------------------------------

class TestHelpers:
    def test_nat_of_nat(self):
        assert nat(5) == 5

    def test_nat_of_other_is_zero(self):
        assert nat(ident()) == 0
        assert nat(data(0, 1)) == 0

    def test_arity_of_law(self):
        assert arity(law(3, 0, 0)) == 3

    def test_arity_of_law_with_non_nat_arity_is_zero(self):
        assert arity(law(data(0, 1), 0, 0)) == 0

    def test_arity_of_pinned_law(self):
        assert arity(pin(law(2, 0, 0))) == 2

    def test_arity_of_pinned_pinned_law(self):
        assert arity(pin(pin(law(2, 0, 0)))) == 2

    def test_pinned_closure_is_inert(self):
        partial = apply(const2(), [7])
        assert arity(partial) == 0          # arity _ = 0 for a closure
        assert arity(pin(partial)) == 0

    def test_arity_of_nat_and_pinned_nat(self):
        assert arity(4) == 0
        assert arity(pin(4)) == 0


# ---------------------------------------------------------------------------
# Evaluation to WHNF, and apply
# ---------------------------------------------------------------------------

class TestApply:
    def test_saturated_call_runs(self):
        assert apply(ident(), [9]) == 9

    def test_unsaturated_call_is_closure(self):
        c = apply(const2(), [5])
        assert is_clo(c, n=1)
        assert apply(c, [6]) == 5          # closure's args come first

    def test_oversaturated_call_runs_on(self):
        # \x -> ident, applied to 3 and 4: runs on 3, result applied to 4.
        k = law(1, 0, q(ident()))
        assert apply(k, [3, 4]) == 4

    def test_arity_zero_head_is_data(self):
        d = apply(5, [1, 2])
        assert is_clo(d, head=5, n=2)

    def test_arity_zero_law_is_inert(self):
        z = law(0, 0, 7)
        d = apply(z, [1])
        assert is_clo(d, n=1)

    def test_pinned_closure_as_head_is_data(self):
        p = pin(apply(const2(), [5]))
        d = apply(p, [6])
        assert is_clo(d, head=p, n=1)

    def test_variable_zero_is_the_head(self):
        f = law(1, 0, 0)                    # returns itself
        assert deref(apply(f, [1])) is f

    def test_eval_of_value_is_itself(self):
        lw = ident()
        assert eval_(lw) is lw
        assert eval_(3) == 3


class TestMemoAndHole:
    def test_memo_evaluates(self):
        f = law(1, 0, memo(call(INC, 1)))
        assert apply(f, [4]) == 5

    def test_self_referencing_memo_hits_hole(self):
        # let x = (1 x) in x : forcing x forces the memo, which forces x.
        f = law(1, 0, lets(memo(2), 2))
        with pytest.raises(PlanCrash):
            apply(f, [0])

    def test_let_bound_to_itself_crashes(self):
        # planspec: E[({1 "loop" 1[2 2]} 0)]==>CRASH[]
        f = law(1, 0, lets(2, 2))
        with pytest.raises(PlanCrash):
            apply(f, [0])


# ---------------------------------------------------------------------------
# call: primop bodies, reserved bodies, selectors, lets, inst
# ---------------------------------------------------------------------------

class TestCall:
    def test_reserved_body_crashes(self):
        with pytest.raises(PlanCrash):
            apply(law(1, 0, data(3, 0)), [1])

    def test_primop_body_wrong_arg_count_crashes(self):
        bad_inc = law(2, 0, data(2, 3))      # Inc wants 1 argument
        with pytest.raises(PlanCrash):
            apply(bad_inc, [1, 2])

    def test_unknown_primop_crashes(self):
        with pytest.raises(PlanCrash):
            apply(law(1, 0, data(2, 9)), [1])

    def test_selector_body_law(self):
        # Body is a law: the call, head replaced by the name 7, is passed
        # to it.  The identity selector returns that call as data.
        sel = law(2, 7, ident())
        d = apply(sel, [1, 2])
        assert is_clo(d, head=7, n=2)
        assert [deref(x) for x in deref(d).y] == [1, 2]

    def test_selector_body_pin(self):
        sel = law(1, 9, pin(ident()))
        d = apply(sel, [3])
        assert is_clo(d, head=9, n=1)

    def test_selector_name_that_is_a_law_runs(self):
        # The name is a law of arity 1, so the call (name x) runs.
        sel = law(1, ident(), ident())
        assert apply(sel, [8]) == 8

    def test_one_arg_1_at_top_is_memo_not_let(self):
        f = law(1, 0, memo(1))
        assert apply(f, [6]) == 6


class TestInst:
    def test_nat_below_vars_is_variable(self):
        assert apply(law(2, 0, 2), [5, 6]) == 6

    def test_nat_at_or_above_vars_is_constant(self):
        assert apply(law(2, 0, 3), [5, 6]) == 3

    def test_quote_is_constant(self):
        assert apply(law(2, 0, q(1)), [5, 6]) == 1

    def test_nary_call(self):
        # (0 const2 1 2) -> const2 x y -> x
        f = law(2, 0, call(q(const2()), 1, 2))
        assert apply(f, [5, 6]) == 5

    def test_call_with_variable_head(self):
        f = law(2, 0, call(1, 2))           # x y -> x y
        assert apply(f, [ident(), 4]) == 4

    def test_other_closure_is_constant(self):
        c = data(7, 1, 2)                   # head 7: not a body form
        f = law(1, 0, c)
        d = apply(f, [0])
        assert is_clo(d, head=7, n=2)
        assert [deref(x) for x in deref(d).y] == [1, 2]

    def test_constant_law_inside_body(self):
        f = law(1, 0, call(q(ident()), 1))
        assert apply(f, [5]) == 5


class TestLets:
    def test_let_binding_visible_in_result(self):
        # x -> let y = inc x in y
        f = law(1, 0, lets(call(INC, 1), 2))
        assert apply(f, [4]) == 5

    def test_lets_see_each_other(self):
        # x -> let a = inc b; b = inc x in a
        f = law(1, 0, lets(call(INC, 3), call(INC, 1), 2))
        assert apply(f, [0]) == 2

    def test_lets_extend_variable_numbering(self):
        # vars: 0 self, 1 x, 2 a; nat 3 is a constant
        f = law(1, 0, lets(1, 3))
        assert apply(f, [9]) == 3

    def test_cyclic_data_via_let(self, strategy):
        # let xs = [1 xs] in xs : head is 1, tail is xs again.
        f = law(1, 0, lets(call(q(0), q(1), 2), 2))
        xs = apply(f, [0])
        assert is_clo(xs, head=0, n=2)
        assert deref(eval_(deref(xs).y[0])) == 1
        tail = deref(eval_(deref(xs).y[1]))
        assert is_clo(tail, head=0, n=2)
        assert deref(eval_(tail.y[0])) == 1
        if strategy:
            # By need, the binding's value is recorded: a true cycle.
            assert tail is deref(xs)


# ---------------------------------------------------------------------------
# Primops
# ---------------------------------------------------------------------------

class TestPrimops:
    def test_pin(self):
        p = apply(PIN_OP, [3])
        assert type(p) is Node and p.k == PIN and deref(p.x) == 3

    def test_pin_contents_are_whnf(self):
        f = law(1, 0, call(PIN_OP, call(INC, 1)))
        p = apply(f, [1])
        assert deref(p.x) == 2

    def test_law(self):
        lw = apply(LAW_OP, [1, 0, 1])
        assert lw.k == LAW and apply(lw, [11]) == 11

    def test_law_normalises_parts(self):
        f = law(1, 0, call(LAW_OP, call(INC, q(0)), q(0), 1))
        lw = apply(f, [1])
        assert deref(lw.x) == 1             # arity was a thunk; now 1
        assert apply(lw, [5]) == 5

    def test_force_normalises_closure_args(self):
        f = law(1, 0, call(FORCE, call(q(4), call(INC, 1))))
        d = apply(f, [1])
        assert is_clo(d, head=4, n=1)
        assert type(deref(d).y[0]) is int and deref(d).y[0] == 2

    def test_inc(self):
        assert apply(INC, [41]) == 42

    def test_inc_of_non_nat_is_one(self):
        assert apply(INC, [ident()]) == 1

    def test_primop_arities(self):
        assert [arity(primop(t)) for t in range(5)] == [1, 3, 1, 1, 7]


class TestElim:
    # elim c p l a z m o; c is never used.
    P = law(1, 0, call(q(10), 1))           # tag the result 10[i]
    L = law(3, 0, call(q(11), 1, 2, 3))
    A = law(2, 0, call(q(12), 1, 2))
    M = law(1, 0, call(q(13), 1))

    def run(self, o, c=0):
        return apply(ELIM, [c, self.P, self.L, self.A, 99, self.M, o])

    def test_first_argument_is_never_used(self):
        crasher = law(1, 0, data(3, 0))
        hole = core.Node(core.HOLE)
        assert self.run(0, c=hole) == 99
        assert self.run(0, c=crasher) == 99

    def test_zero(self):
        assert self.run(0) == 99

    def test_succ(self):
        r = self.run(5)
        assert is_clo(r, head=13, n=1) and deref(deref(r).y[0]) == 4

    def test_pin(self):
        r = self.run(pin(3))
        assert is_clo(r, head=10, n=1) and deref(deref(r).y[0]) == 3

    def test_law(self):
        r = self.run(law(2, 5, 6))
        assert is_clo(r, head=11, n=3)
        assert [deref(x) for x in deref(r).y] == [2, 5, 6]

    def test_closure_one_arg(self):
        r = self.run(data(4, 7))
        assert is_clo(r, head=12, n=2)
        h, x = (deref(y) for y in deref(r).y)
        assert h == 4 and x == 7

    def test_closure_many_args_splits_last(self):
        r = self.run(data(4, 7, 8, 9))
        h, x = (deref(y) for y in deref(r).y)
        assert is_clo(h, head=4, n=2) and x == 9

    def test_partial_application_is_a_closure(self):
        r = self.run(apply(const2(), [1]))
        assert is_clo(r, head=12, n=2)


# ---------------------------------------------------------------------------
# Full normalisation
# ---------------------------------------------------------------------------

class TestNorm:
    def test_norm_sets_forced(self):
        d = norm(data(4, 1))
        assert deref(d).forced

    def test_norm_pin_contents(self):
        f = law(1, 0, call(PIN_OP, call(q(4), call(INC, 1))))
        p = apply(f, [1])
        assert type(deref(p.x).y[0]) is not int      # a thunk, by name
        norm(p)
        assert deref(deref(p.x).y[0]) == 2

    def test_norm_cycle_never_finishes(self, strategy):
        # xs = [1 xs]: the head is a constant, so the closure is built at
        # once and the cycle is in memory either way.
        f = law(1, 0, lets(call(q(0), q(1), 2), 2))
        xs = apply(f, [0])
        with pytest.raises(PlanDiverge):
            norm(xs)

    def test_norm_cycle_through_a_variable_head(self, strategy):
        # xs = (h 1 xs) with h the argument: by need it is a cycle in
        # memory; by name it unfolds forever.
        f = law(1, 0, lets(call(1, q(1), 2), 2))
        xs = apply(f, [0])
        with pytest.raises(PlanDiverge if strategy else PlanTooDeep):
            norm(xs)

    def test_forcing_a_cyclic_let_never_finishes(self, strategy):
        f = law(1, 0, lets(call(q(0), q(1), 2), call(FORCE, 2)))
        with pytest.raises(PlanDiverge):
            apply(f, [0])
        g = law(1, 0, lets(call(1, q(1), 2), call(FORCE, 2)))
        with pytest.raises(PlanDiverge if strategy else PlanTooDeep):
            apply(g, [0])

    def test_let_table_inside_a_call_is_a_constant(self):
        # (1 d r) only means a let table at the top of a body.
        f = law(1, 0, call(FORCE, lets(5, 6)))
        d = apply(f, [0])
        assert is_clo(d, head=1, n=2)

    def test_law_parts_are_normal(self):
        lw = law(1, 0, call(q(data(4, 1)), 1))
        assert deref(lw.z).forced


# ---------------------------------------------------------------------------
# Strategy and stack depth
# ---------------------------------------------------------------------------

def countdown():
    """go n = elim 0 0 0 0 99 go n : returns 99 after n steps."""
    return law(1, 0, elim_call(q(0), q(0), q(0), q(0), 99, 0, 1))


class TestStrategy:
    def test_tail_loop_runs_in_constant_stack(self):
        assert apply(countdown(), [100_000]) == 99

    def test_by_name_recomputes_and_by_need_shares(self, monkeypatch, strategy):
        calls = {"inc": 0}
        real = core._call

        def counting(h, xs):
            if h is INC:
                calls["inc"] += 1
            return real(h, xs)

        monkeypatch.setattr(core, "_call", counting)
        # x -> let y = inc x in [y y], normalised: y is forced twice.
        f = law(1, 0, lets(call(INC, 1), call(q(0), 2, 2)))
        from marduk.v1.notation import show_value
        assert show_value(norm(apply(f, [0]))) == "[1 1]"
        # By name each force recomputes y; by need the first is recorded.
        assert calls["inc"] == (1 if strategy else 2)

