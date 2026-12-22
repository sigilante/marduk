"""PLAN v1 evaluator: a rule-for-rule transcription of the PLAN v1
specification ("PLAN: the specification", first version).

This module stands beside :mod:`marduk.runtime`, which implements the
older Reaver semantics (``plan-spec.txt``: pinned-nat opcodes 0 and 66,
6-argument Elim, nested let chains).  Nothing here imports from it.

Representation
--------------

Naturals are Python ``int``.  Every other node is a :class:`Node`, a
mutable cell, because the spec's ``set`` and ``alias`` overwrite nodes in
place.  The kinds are:

* ``LAW``  — ``Law a m b``: ``x`` = a, ``y`` = m, ``z`` = b.
* ``PIN``  — ``Pin x``: ``x`` = contents; ``z`` = its seed hash once
  :mod:`marduk.v1.seed` has computed it.
* ``CLO``  — closure ``f[x1 .. xk]``: ``x`` = head, ``y`` = tuple of args.
* ``THK``  — ``Thk f x``, a binary application by name.
* ``MEMO`` — ``Memo x``, the expression ``x`` by need.
* ``HOLE`` — a memo being evaluated, or a let slot not yet filled.
* ``IND``  — an indirection made by ``alias``: ``x`` = target.

Every node has the spec's *forced* flag.  Naturals count as forced.

Spec ambiguities, and the reading taken here
-------------------------------------------

* ``arity (Pin _[*_]) = 0``.  The spec says ``f[]`` is ``f`` itself, so
  ``_[*_]`` could match any value, which would make the next clause,
  ``arity (Pin i) = arity i``, unreachable.  We read ``_[*_]`` as
  "a closure" (as ``f[..]`` is defined to mean), so a pinned closure is
  inert and a pinned law keeps its arity.
* Normalising a cyclic value never finishes, per the spec.  Rather than
  loop, :func:`norm` raises :class:`PlanDiverge` when it re-enters a node
  it is already normalising.  A cyclic let evaluated by name whose cycle
  passes through a call (a thunk) is not a cycle in memory: it unfolds
  into fresh nodes without end, and stops with :class:`PlanTooDeep` at
  the depth limit instead.
* A let slot bound to itself (``a = a``, or ``a = b; b = a``) would be an
  indirection to itself.  It stays a hole, so forcing it crashes, and a
  binding that is never used does no harm.  This is what ``planspec``
  gives for the spec's own test program (``E[({1 "loop" 1[2 2]} 0)]``),
  and what planchez does.

One departure from the letter of the rules
------------------------------------------

A call in a law body whose head is a constant, and which its arguments
leave short of the head's arity, builds its closure at once instead of a
thunk that would build it (see ``_short_call``).  No value and no crash
changes.  planchez's compiler does the same, so results in weak head
normal form print alike.  A let such as ``xs = [1 xs]`` is then a cycle
in memory under either strategy, so it stops with :class:`PlanDiverge`
rather than :class:`PlanTooDeep`.

Outcomes
--------

:class:`PlanCrash` means the rules crash.  :class:`PlanDiverge` means they
would never finish.  :class:`PlanTooDeep` is a limit of this
implementation and says nothing about the program.  They are unrelated
classes, so ``except PlanCrash`` catches only real crashes.

Evaluation strategy
-------------------

The spec evaluates thunks by name: evaluating a ``Thk`` does not record
its value.  That is the default here.  ``set_memoize(True)`` records the
value of every evaluated thunk (by need).  For a program that finishes,
the two modes are meant to agree, and testing has found no exception.
For a program that never finishes they can differ: by need, a shared memo
can meet its own hole and crash where the rules unfold forever.  By name
is therefore the reference.  By need also keeps every thunk of a tail
loop until the loop ends, so such loops use memory linear in their length.
"""

from __future__ import annotations

import sys
from typing import Any, Iterable, Sequence

__all__ = [
    "Node", "PlanCrash", "PlanDiverge", "PlanTooDeep",
    "LAW", "PIN", "CLO", "THK", "MEMO", "HOLE", "IND",
    "law", "pin", "clo", "data",
    "eval_", "apply", "norm", "arity", "nat", "deref",
    "primop", "PRIMOPS",
    "set_memoize", "memoize_enabled", "set_max_depth",
]

# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

LAW, PIN, CLO, THK, MEMO, HOLE, IND = range(7)
_KIND_NAMES = ("Law", "Pin", "Clo", "Thk", "Memo", "Hole", "Ind")


class PlanCrash(Exception):
    """The rules crash: a failed ``:=`` match, ``crash``, a hole forced,
    a reserved ``(3 t)`` body, or an unknown primop."""


class PlanDiverge(Exception):
    """The rules would never finish (normalising a cyclic value).  Raised
    instead of looping.  Not a crash: the rules give no result at all."""


class PlanTooDeep(RuntimeError):
    """Python ran out of stack.  This is a limit of this implementation,
    not a result of the rules: the computation may be finite but deep
    (a long structure to normalise) or infinite (normalising a value that
    unfolds forever, such as a cyclic let evaluated by name)."""


class Node:
    __slots__ = ("k", "x", "y", "z", "forced")

    def __init__(self, k: int, x: Any = None, y: Any = None, z: Any = None):
        self.k = k
        self.x = x
        self.y = y
        self.z = z
        self.forced = False

    def __repr__(self) -> str:  # debugging aid only
        k = self.k
        if k == LAW:
            return f"Law({self.x!r}, {self.y!r}, {self.z!r})"
        if k == PIN:
            return f"Pin({self.x!r})"
        if k == CLO:
            return f"{self.x!r}[{' '.join(repr(a) for a in self.y)}]"
        if k == THK:
            return f"Thk({self.x!r}, {self.y!r})"
        if k == MEMO:
            return f"Memo({self.x!r})"
        if k == HOLE:
            return "Hole"
        return f"Ind({self.x!r})"


Value = Any  # int | Node


def deref(v: Value) -> Value:
    """Follow indirections."""
    while type(v) is Node and v.k == IND:
        v = v.x
    return v


def _alias(o: Node, target: Value) -> None:
    """``alias o target``: make ``o`` an indirection to ``target``."""
    target = deref(target)
    if target is o:
        # A let binding that is exactly its own variable, directly or
        # through a chain of aliases.  It stays a hole, which crashes when
        # forced, as planspec gives.
        return
    o.k, o.x, o.y, o.z = IND, target, None, None


# ---------------------------------------------------------------------------
# Host constructors
# ---------------------------------------------------------------------------

def nat(v: Value) -> int:
    """``nat``: a value read as a natural; anything else counts as 0."""
    v = deref(v)
    return v if type(v) is int else 0


def _clo(head: Value, args: Sequence[Value]) -> Value:
    """``h[*xs]`` with no checks.  ``f[]`` is ``f``."""
    if not args:
        return head
    return Node(CLO, head, tuple(args))


def _check(*vs: Value) -> None:
    """Reject host values that are not PLAN values.  Shallow."""
    for v in vs:
        if type(v) is Node:
            continue
        if type(v) is not int:
            raise TypeError(f"not a PLAN value: {v!r}")
        if v < 0:
            raise ValueError(f"naturals are not negative: {v}")


#: Importing marduk raises Python's recursion limit to 50,000.  From 3.12
#: that is safe: a Python-to-Python call uses no C stack, and a call that
#: does (through a builtin or a jet) is counted against a separate C limit
#: that raises RecursionError.  On 3.10 and 3.11 deep recursion would
#: overflow the C stack and kill the process before reaching the limit,
#: so there evaluation runs under a lower one.
_STACK_LIMIT = None if sys.version_info >= (3, 12) else 5_000


def _guard(fn, *args):
    """Run an internal rule, reporting stack exhaustion as PlanTooDeep."""
    limit = sys.getrecursionlimit()
    try:
        if _STACK_LIMIT is not None and limit > _STACK_LIMIT:
            sys.setrecursionlimit(_STACK_LIMIT)
        return fn(*args)
    except RecursionError:
        raise PlanTooDeep("Python stack exhausted") from None
    finally:
        if sys.getrecursionlimit() != limit:
            sys.setrecursionlimit(limit)


def clo(head: Value, *args: Value) -> Value:
    """Build a value ``head[*args]`` by applying, as the rules do."""
    return apply(head, args)


def data(tag: int, *args: Value) -> Value:
    """An inert closure with a natural head, such as ``[x y]`` (tag 0)."""
    if type(tag) is not int:
        raise TypeError("data: tag must be a natural")
    _check(tag, *args)
    return _clo(tag, args)


def law(a: Value, m: Value, b: Value) -> Node:
    """Make a law as primop 1 does: ``Law (norm a) (norm m) (norm b)``."""
    _check(a, m, b)
    return Node(LAW, norm(a), norm(m), norm(b))


def pin(x: Value) -> Node:
    """Make a pin as primop 0 does: ``Pin (eval x)``."""
    return Node(PIN, eval_(x))


def eval_(x: Value) -> Value:
    """``eval``: evaluate to weak head normal form."""
    _check(x)
    return _guard(_eval, x)


def apply(h: Value, xs: Sequence[Value]) -> Value:
    """Apply ``h`` to the arguments ``xs`` and evaluate the result."""
    _check(h, *xs)
    return _guard(_eval, _thunks(h, xs))


def norm(x: Value) -> Value:
    """``norm``: normalise fully.  Closures are normalised in place."""
    _check(x)
    return _guard(_norm, x)


# ---------------------------------------------------------------------------
# Helpers: arity, law
# ---------------------------------------------------------------------------

def arity(v: Value) -> int:
    """Arguments ``v`` still needs; 0 means inert."""
    v = deref(v)
    while type(v) is Node:
        k = v.k
        if k == LAW:
            return nat(v.x)
        if k == PIN:
            inner = deref(v.x)
            if type(inner) is Node and inner.k == CLO:
                return 0          # arity (Pin _[*_]) = 0
            v = inner             # arity (Pin i) = arity i
            continue
        return 0
    return 0


def _law_of(h: Value) -> Node:
    h = deref(h)
    while type(h) is Node and h.k == PIN:
        h = deref(h.x)
    if type(h) is not Node or h.k != LAW:
        raise PlanCrash(("call: head is not a law", h))
    return h


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

_MEMOIZE = False


def set_memoize(enabled: bool) -> None:
    """By need (True) or by name (False, the spec's default)."""
    global _MEMOIZE
    _MEMOIZE = bool(enabled)


def memoize_enabled() -> bool:
    return _MEMOIZE


def _eval(x: Value) -> Value:
    """The rule ``eval``.

    Saturated calls are trampolined: ``eval (Thk f x)`` applies, and a
    saturated application continues the loop on ``call h xs`` instead of
    recursing, so a tail-recursive PLAN loop runs in constant Python
    stack.
    """
    chain: list[Node] = []        # thunks whose value is this loop's result
    while True:
        x = deref(x)
        if type(x) is int:
            break
        k = x.k
        if k == THK:
            if _MEMOIZE:
                chain.append(x)
            h = _eval(x.x)
            xs: list[Value] = [x.y]
            # apply h xs, inlined so a saturated call loops.
            while True:
                h = deref(h)
                while type(h) is Node and h.k == CLO:
                    xs = list(h.y) + xs
                    h = deref(h.x)
                ar = arity(h)
                n = len(xs)
                if ar == 0 or ar > n:
                    x = _clo(h, xs)
                    break
                if ar == n:
                    x = _call(h, xs)
                    break
                h = _eval(_call(h, xs[:ar]))
                xs = xs[ar:]
            # A saturated call yields an expression to evaluate; an
            # unsaturated one yields a closure in WHNF.  Either way, loop.
            continue
        if k == MEMO:
            inner = x.x
            x.k, x.x = HOLE, None
            try:
                v = _eval(inner)
            except BaseException:
                # The evaluation gave no value, so put the memo back: a
                # host that retries must not meet a stale hole.  Plain
                # assignment, because the stack may be exhausted.
                x.k, x.x = MEMO, inner
                raise
            _alias(x, v)
            x = v
            break
        if k == HOLE:
            raise PlanCrash("eval: hole")
        break
    for t in chain:
        _alias(t, x)
    return x


#: Active native code: (law name, arity) -> function, for pinned laws.
#: Managed by marduk.v1.jets.
_JETS: dict[tuple[int, int], Any] = {}


def _jet_for(h: Value):
    """The jet for a saturated call of ``h``, if ``h`` is a pinned law (or
    a pin of one) whose name and arity have one."""
    h = deref(h)
    if type(h) is not Node or h.k != PIN:
        return None
    while type(h) is Node and h.k == PIN:
        h = deref(h.x)
    if type(h) is not Node or h.k != LAW:
        return None
    m, a = deref(h.y), deref(h.x)
    if type(m) is not int or type(a) is not int:
        return None
    return _JETS.get((m, a))


def _call(h: Value, xs: list[Value]) -> Value:
    """``call``: run a saturated call; the variables are ``h`` then ``xs``."""
    if _JETS:
        jet = _jet_for(h)
        if jet is not None:
            return jet(*xs)
    lw = _law_of(h)
    m, b = lw.y, deref(lw.z)
    if type(b) is Node:
        k = b.k
        if k == CLO:
            head = deref(b.x)
            args = b.y
            if head == 2 and len(args) == 1:
                return _op(args[0], xs)
            if head == 3 and len(args) == 1:
                raise PlanCrash("call: reserved body (3 t)")
            if head == 1 and len(args) >= 2:
                return _lets([h, *xs], list(args[:-1]), args[-1])
        elif k == PIN or k == LAW:
            # A selector: the call, with its head replaced by the law's
            # name, is passed to the body.
            return Node(THK, b, _thunks(m, xs))
    return _inst([h, *xs], b)


def _thunks(f: Value, xs: Iterable[Value]) -> Value:
    for x in xs:
        f = Node(THK, f, x)
    return f


def _inst(vs: list[Value], b: Value) -> Value:
    """``inst``: instantiate a law body with the variables ``vs``."""
    b = deref(b)
    if type(b) is int:
        return vs[b] if b < len(vs) else b
    if b.k == CLO:
        head = deref(b.x)
        args = b.y
        if head == 0:
            if len(args) == 1:
                return args[0]                          # (0 x): constant
            short = _short_call(vs, args)
            if short is not None:
                return short
            f = _inst(vs, args[0])                      # (0 f x ..): call
            return _thunks(f, [_inst(vs, a) for a in args[1:]])
        if head == 1 and len(args) == 1:
            return Node(MEMO, _inst(vs, args[0]))       # (1 x): by need
    return b


def _short_call(vs: list[Value], args: Sequence[Value]) -> Value | None:
    """The closure a call ``(0 f x ..)`` builds, if its head, flattened
    through nested calls, is a constant that the arguments leave short of
    its arity (or inert).  Evaluating the thunks would build the same
    closure without evaluating anything, so no value or crash changes; it
    is what planchez's compiler does (``norm-call``, ``immediate?``), and
    makes results print as it prints them.  ``None`` otherwise."""
    rest: list[Value] = list(args[1:])
    f = deref(args[0])
    while True:
        if type(f) is int:
            if f < len(vs):
                return None                     # a variable
            break                               # a natural constant
        if f.k != CLO:
            break                               # a law or pin: itself
        fh = deref(f.x)
        if fh == 1 and len(f.y) == 1:
            return None                         # (1 x): a memo
        if fh != 0:
            break                               # a closure: itself
        if len(f.y) == 1:
            f = f.y[0]                          # (0 c)
            break
        rest = list(f.y[1:]) + rest             # (0 g y ..) as the head
        f = deref(f.y[0])
    f = deref(f)
    items: list[Value] = []
    if type(f) is Node and f.k == CLO:
        items = list(f.y)
        f = deref(f.x)
    if type(f) is Node and f.k not in (LAW, PIN):
        return None
    ar = arity(f)
    if ar != 0 and len(items) + len(rest) >= ar:
        return None
    return _clo(f, items + [_inst(vs, a) for a in rest])


def _lets(vs: list[Value], ds: list[Value], r: Value) -> Value:
    hs = [Node(HOLE) for _ in ds]
    ws = vs + hs
    for h, d in zip(hs, ds):
        _alias(h, _inst(ws, d))
    return _inst(ws, r)


# ---------------------------------------------------------------------------
# Primops
# ---------------------------------------------------------------------------

def _op(t: Value, xs: list[Value]) -> Value:
    t = deref(t)
    n = len(xs)
    if t == 0 and n == 1:
        return Node(PIN, _eval(xs[0]))
    if t == 1 and n == 3:
        return Node(LAW, _norm(xs[0]), _norm(xs[1]), _norm(xs[2]))
    if t == 2 and n == 1:
        return _norm(xs[0])
    if t == 3 and n == 1:
        return nat(_eval(xs[0])) + 1
    if t == 4 and n == 7:
        _c, p, l, a, z, m, o = xs
        return _elim(p, l, a, z, m, _eval(o))
    raise PlanCrash(("op: no primop", t, n))


def _elim(p: Value, l: Value, a: Value, z: Value, m: Value, o: Value) -> Value:
    o = deref(o)
    if type(o) is int:
        return z if o == 0 else Node(THK, m, o - 1)
    k = o.k
    if k == PIN:
        return Node(THK, p, o.x)
    if k == LAW:
        return _thunks(l, (o.x, o.y, o.z))
    if k == CLO:
        args = o.y
        return _thunks(a, (_clo(o.x, args[:-1]), args[-1]))
    raise PlanCrash(("elim: not a value", o))


#: Primop tag -> arity.
PRIMOPS = {0: 1, 1: 3, 2: 1, 3: 1, 4: 7}
_PRIMOP_NAMES = {0: "Pin", 1: "Law", 2: "Force", 3: "Inc", 4: "Elim"}


def primop(t: int, name: Value | None = None) -> Node:
    """The pinned law for primop ``t``: ``Pin (Law arity name (2 t))``."""
    if type(t) is not int or t not in PRIMOPS:
        raise ValueError(f"no primop {t}")
    if name is None:
        name = int.from_bytes(_PRIMOP_NAMES[t].encode(), "little")
    _check(name)
    return Node(PIN, Node(LAW, PRIMOPS[t], name, _clo(2, (t,))))


# ---------------------------------------------------------------------------
# Full normalisation
# ---------------------------------------------------------------------------

_MAX_DEPTH = 200_000


def set_max_depth(n: int) -> None:
    """How deeply nested a value :func:`norm` will follow before raising
    :class:`PlanTooDeep`.  The bound exists because a value that unfolds
    forever would otherwise use all memory."""
    global _MAX_DEPTH
    _MAX_DEPTH = n


def _norm(x: Value) -> Value:
    """The rules ``norm``, ``renorm`` and ``norms``, with an explicit
    stack.  Children are evaluated and normalised head first, then
    arguments left to right, as the rules do."""
    active: set[int] = set()
    # Frames: [node, children, normalised children so far]
    stack: list[tuple[Node, tuple, list]] = []
    while True:
        o = deref(_eval(x))
        if type(o) is Node and not o.forced:
            if o.k == CLO or o.k == PIN:
                if id(o) in active:
                    raise PlanDiverge("norm: cyclic value")
                if len(stack) >= _MAX_DEPTH:
                    raise PlanTooDeep("norm: depth limit reached")
                active.add(id(o))
                kids = (o.x, *o.y) if o.k == CLO else (o.x,)
                stack.append((o, kids, []))
                x = kids[0]
                continue
            o.forced = True
        # ``o`` is normal: hand it to its parent, finishing every parent
        # whose last child this was.
        while True:
            if not stack:
                return o
            node, kids, done = stack[-1]
            done.append(o)
            if len(done) < len(kids):
                x = kids[len(done)]
                break
            stack.pop()
            active.discard(id(node))
            if node.k == CLO:                  # only closures are overwritten
                node.x, node.y = done[0], tuple(done[1:])
            node.forced = True
            o = node
