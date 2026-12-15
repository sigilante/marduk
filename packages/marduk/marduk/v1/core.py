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
* ``PIN``  — ``Pin x``: ``x`` = contents.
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
  it is already normalising.  That node's normalisation could never have
  finished, so the only observable difference is that the program stops.
  By name, a cyclic let is not a cycle in memory: each evaluation of the
  binding builds a fresh node, so normalising it unfolds without end and
  stops with :class:`PlanTooDeep` instead.

Evaluation strategy
-------------------

The spec evaluates thunks by name: evaluating a ``Thk`` does not record
its value.  That is the default here.  ``set_memoize(True)`` records the
value of every evaluated thunk (by need).  The two modes give the same
results; only the cost differs.  Tests run both.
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
    "set_memoize", "memoize_enabled",
]

# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

LAW, PIN, CLO, THK, MEMO, HOLE, IND = range(7)
_KIND_NAMES = ("Law", "Pin", "Clo", "Thk", "Memo", "Hole", "Ind")


class PlanCrash(Exception):
    """The rules crash: a failed ``:=`` match, ``crash``, a hole forced,
    a reserved ``(3 t)`` body, or an unknown primop."""


class PlanDiverge(PlanCrash):
    """The rules would never finish (normalising a cyclic value).  Raised
    instead of looping; a conforming program never observes a result."""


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


def _set(o: Node, src: Value) -> Node:
    """``set o src``: overwrite ``o`` with ``src``'s contents and flag."""
    if type(src) is int:
        # A natural cannot be copied into a cell's fields; an indirection
        # to it is observationally the same.
        o.k, o.x, o.y, o.z = IND, src, None, None
        o.forced = True
        return o
    o.k, o.x, o.y, o.z = src.k, src.x, src.y, src.z
    o.forced = src.forced
    return o


_SELF_LOOP = object()


def _alias(o: Node, target: Value) -> None:
    """``alias o target``: make ``o`` an indirection to ``target``."""
    target = deref(target)
    if target is o:
        # A let binding that is exactly its own variable: the spec makes
        # an indirection to itself, which evaluation never leaves.  Keep
        # the hole and mark it, so forcing it raises PlanDiverge.
        o.z = _SELF_LOOP
        return
    o.k, o.x, o.y, o.z = IND, target, None, None


def _forced(v: Value) -> bool:
    v = deref(v)
    return type(v) is int or v.forced


def _setforced(v: Value) -> Value:
    v = deref(v)
    if type(v) is Node:
        v.forced = True
    return v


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


def clo(head: Value, *args: Value) -> Value:
    """Build a value ``head[*args]`` by applying, as the rules do."""
    if not args:
        return head
    return apply(eval_(head), list(args))


def data(tag: int, *args: Value) -> Value:
    """An inert closure with a natural head, such as ``[x y]`` (tag 0)."""
    if type(tag) is not int:
        raise TypeError("data: tag must be a natural")
    return _clo(tag, args)


def law(a: Value, m: Value, b: Value) -> Node:
    """Make a law as primop 1 does: ``Law (norm a) (norm m) (norm b)``."""
    return Node(LAW, norm(a), norm(m), norm(b))


def pin(x: Value) -> Node:
    """Make a pin as primop 0 does: ``Pin (eval x)``."""
    return Node(PIN, eval_(x))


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


def eval_(x: Value) -> Value:
    """``eval``: evaluate to weak head normal form.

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
            h = eval_(x.x)
            xs: list[Value] = [x.y]
            # apply h xs, inlined so a saturated call loops.
            while True:
                h = deref(h)
                if type(h) is Node and h.k == CLO:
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
                h = eval_(_call(h, xs[:ar]))
                xs = xs[ar:]
            # A saturated call yields an expression to evaluate; an
            # unsaturated one yields a closure in WHNF.  Either way, loop.
            continue
        if k == MEMO:
            inner = x.x
            _set(x, Node(HOLE))
            v = eval_(inner)
            _alias(x, v)
            x = v
            break
        if k == HOLE:
            if x.z is _SELF_LOOP:
                raise PlanDiverge("eval: indirection to itself")
            raise PlanCrash("eval: hole")
        break
    for t in chain:
        _alias(t, x)
    return x


def apply(h: Value, xs: list[Value]) -> Value:
    """``apply``: apply a value in WHNF to arguments."""
    if not xs:
        return eval_(h)
    return eval_(_thunks(h, xs))


def _call(h: Value, xs: list[Value]) -> Value:
    """``call``: run a saturated call; the variables are ``h`` then ``xs``."""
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
            f = _inst(vs, args[0])                      # (0 f x ..): call
            return _thunks(f, [_inst(vs, a) for a in args[1:]])
        if head == 1 and len(args) == 1:
            return Node(MEMO, _inst(vs, args[0]))       # (1 x): by need
    return b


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
        return Node(PIN, eval_(xs[0]))
    if t == 1 and n == 3:
        return Node(LAW, norm(xs[0]), norm(xs[1]), norm(xs[2]))
    if t == 2 and n == 1:
        return norm(xs[0])
    if t == 3 and n == 1:
        return nat(eval_(xs[0])) + 1
    if t == 4 and n == 7:
        _c, p, l, a, z, m, o = xs
        return _elim(p, l, a, z, m, eval_(o))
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
    if t not in PRIMOPS:
        raise ValueError(f"no primop {t}")
    if name is None:
        name = int.from_bytes(_PRIMOP_NAMES[t].encode(), "little")
    return Node(PIN, Node(LAW, PRIMOPS[t], name, _clo(2, (t,))))


# ---------------------------------------------------------------------------
# Full normalisation
# ---------------------------------------------------------------------------

def norm(x: Value) -> Value:
    """``norm``: normalise fully.

    Raises :class:`PlanDiverge` on a cycle in memory, and
    :class:`PlanTooDeep` if Python's stack runs out first.
    """
    try:
        return _norm(x, set())
    except RecursionError:
        raise PlanTooDeep("norm: Python stack exhausted") from None


def _norm(x: Value, active: set[int]) -> Value:
    return _setforced(_renorm(eval_(x), active))


def _renorm(o: Value, active: set[int]) -> Value:
    o = deref(o)
    if _forced(o):
        return o
    key = id(o)
    if key in active:
        raise PlanDiverge("norm: cyclic value")
    k = o.k
    if k == CLO:
        active.add(key)
        try:
            f = _norm(o.x, active)
            xs = tuple(_norm(a, active) for a in o.y)
        finally:
            active.discard(key)
        _set(o, Node(CLO, f, xs))
        return o
    if k == PIN:
        active.add(key)
        try:
            _norm(o.x, active)
        finally:
            active.discard(key)
        return o
    return o


sys.setrecursionlimit(max(sys.getrecursionlimit(), 20000))
