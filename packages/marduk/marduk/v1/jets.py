"""Native code for pinned v1 laws.

The spec allows an implementation to "replace any pinned law with its own
code ... as long as the result is identical" (Conformance).  A jet is a
Python function registered against a law's name and arity, as planchez
does: when a saturated call's head is a pinned law (or a pin of one) with
that name and arity, :func:`marduk.v1.core._call` runs the function on the
unevaluated arguments instead of the law's body.  So any law of that name
and arity, however it was built, gets the jet, and each name can have one
meaning only.

Matching by name and arity is deliberate scaffolding.  The correct key is
the pin's identity, its SHA-256 seed hash (:mod:`marduk.v1.seed`), so that
only the exact law a jet was checked against gets it.  But every change to
a law changes its hash, so while the jetted laws are still changing (as
planchez's are), names are kept.  Once the jet laws are frozen, the key
should become the hash; ``Node.z`` records it on a pin once computed, so the
lookup stays cheap.

Jets are a speed mechanism: the law is the definition, and
``set_jets(False)`` turns every jet off so that the spec path runs.  The
tests check each intrinsic jet against its law that way, and planchez's
arithmetic and ``Equal`` jets on its own laws through ``jets.plan``.

``SeedHash`` is the exception.  It gives a pin's hash, which no PLAN v1
law can compute (``seed.md``: nothing in a running program observes a
pin's hash), so it is a primitive in all but name: whatever body a law
called ``SeedHash`` with arity 1 has, the jet replaces it.  It is in the
table because planchez has it; nothing checks it against a law.

Since a jet replaces any law with its name and arity, a program that
defines its own ``Add`` with two arguments gets planchez's ``Add``
instead, once the table is installed.  The registry starts empty; leave
it so for programs that are not trusted to use these names as planchez
does.

A jet that would need more memory than Python can give (``Bex``, ``Lsh``
of a huge shift) stops with :class:`~marduk.v1.core.PlanTooDeep`, as the
law would exhaust the machine.

Two tables:

* :func:`install_planchez_jets`: planchez's table (``Add``, ``Sub``,
  ``Mul``, ``Div``, ``Equal``, ``SeedHash``), with its meanings.  Ben
  expects to extend it; add names here as it grows.
* :func:`install_intrinsic_jets`: the above, plus native code for the
  rest of :mod:`marduk.v1.intrinsics` (the Reaver-derived names planchez
  does not have).  If planchez later takes one of these names with a
  different meaning, its meaning wins and the intrinsic law must change.
"""

from __future__ import annotations

from typing import Callable

from . import core
from .core import Node, PlanCrash, CLO, PIN, LAW, deref, nat
from .core import _eval, _norm

__all__ = [
    "register_jet", "unregister_jet", "set_jets", "jets_enabled",
    "install_planchez_jets", "install_intrinsic_jets", "clear_jets",
]

_REGISTRY: dict[tuple[int, int], Callable] = {}
_ENABLED = True


def _key(name, arity: int) -> tuple[int, int]:
    if isinstance(name, str):
        name = int.from_bytes(name.encode(), "little")
    return (name, arity)


def _sync() -> None:
    core._JETS = dict(_REGISTRY) if _ENABLED else {}


def register_jet(name, arity: int, fn: Callable) -> None:
    """Run ``fn(*args)`` in place of any pinned law named ``name`` (text or
    a natural) with ``arity`` arguments.  ``fn`` gets the arguments
    unevaluated and must return the value the law would, crashing or
    failing to finish where the law does."""
    _REGISTRY[_key(name, arity)] = fn
    _sync()


def unregister_jet(name, arity: int) -> None:
    _REGISTRY.pop(_key(name, arity), None)
    _sync()


def clear_jets() -> None:
    _REGISTRY.clear()
    _sync()


def set_jets(enabled: bool) -> None:
    global _ENABLED
    _ENABLED = bool(enabled)
    _sync()


def jets_enabled() -> bool:
    """Whether registered jets run.  True by default, with none
    registered; the registry and this switch are process-wide."""
    return _ENABLED


# ---------------------------------------------------------------------------
# Intrinsic jets
# ---------------------------------------------------------------------------

# Identical results include crashes and divergence, so each jet evaluates
# the arguments its law evaluates, in the same order: left to right.

def _n(x) -> int:
    return nat(_eval(x))


def _sub(x, y):
    a = _n(x)
    return max(a - _n(y), 0)


def _rsh(x, n):
    a = _n(x)
    return a >> _n(n)


def _div(x, y):
    a = _n(x)
    b = _n(y)
    return a // b if b else 0


def _mod(x, y):
    a = _n(x)
    b = _n(y)
    return a % b if b else a


#: The largest natural, in bits, a shift jet will build.
MAX_SHIFT_BITS = 1 << 32


def _shift(a: int, n: int) -> int:
    if a and a.bit_length() + n > MAX_SHIFT_BITS:
        raise core.PlanTooDeep("jet: shift result too large")
    return a << n


def _cmp(x, y):
    a, b = _n(x), _n(y)
    return 0 if a < b else (1 if a == b else 2)


def _type(x):
    v = deref(_eval(x))
    if type(v) is int:
        return 0
    return {PIN: 1, LAW: 2, CLO: 3}[v.k]


def _hd(x):
    v = deref(_eval(x))
    while type(v) is Node and v.k == CLO:
        v = deref(v.x)
    return v


def _sz(x):
    v = deref(_eval(x))
    return len(v.y) if type(v) is Node and v.k == CLO else 0


def _unpin(x):
    v = deref(_eval(x))
    return v.x if type(v) is Node and v.k == PIN else 0


def _seq(x, y):
    _eval(x)
    return y


_INTRINSIC_JETS: dict[str, Callable] = {
    "Dec": lambda x: max(_n(x) - 1, 0),
    "Add": lambda x, y: _n(x) + _n(y),
    "Sub": _sub,
    "Mul": lambda x, y: _n(x) * _n(y),
    "Div": _div,
    "Mod": _mod,
    "Eq": lambda x, y: int(_n(x) == _n(y)),
    "Cmp": _cmp,
    "Bex": lambda n: _shift(1, _n(n)),
    "Lsh": lambda x, n: _shift(_n(x), _n(n)),
    "Rsh": _rsh,
    "Type": _type,
    "IsNat": lambda x: int(_type(x) == 0),
    "IsPin": lambda x: int(_type(x) == 1),
    "IsLaw": lambda x: int(_type(x) == 2),
    "IsApp": lambda x: int(_type(x) == 3),
    "Hd": _hd,
    "Sz": _sz,
    "Unpin": _unpin,
    "Seq": _seq,
}


# planchez's table (plan/jets.sls).  Equal normalises both, left then
# right, and compares structurally; SeedHash gives a pin's hash as the
# natural of its 32 bytes then a byte 1, and 0 for anything else.

def _plan_equal(x, y) -> bool:
    stack = [(x, y)]
    while stack:
        a, b = stack.pop()
        a, b = deref(a), deref(b)
        if a is b:
            continue
        if type(a) is int or type(b) is int:
            if not (type(a) is int and type(b) is int and a == b):
                return False
            continue
        if a.k != b.k:
            return False
        if a.k == LAW:
            stack += [(a.x, b.x), (a.y, b.y), (a.z, b.z)]
        elif a.k == PIN:
            stack.append((a.x, b.x))
        elif a.k == CLO:
            if len(a.y) != len(b.y):
                return False
            stack.append((a.x, b.x))
            stack += zip(a.y, b.y)
        else:
            return False
    return True


def _equal(x, y):
    a = _norm(x)
    b = _norm(y)
    return int(_plan_equal(a, b))


def _seed_hash(x):
    from .seed import pin_hash
    v = deref(_eval(x))
    if type(v) is Node and v.k == PIN:
        return int.from_bytes(pin_hash(v) + b"\x01", "little")
    return 0


PLANCHEZ_JETS: dict[tuple[str, int], Callable] = {
    ("Add", 2): _INTRINSIC_JETS["Add"],
    ("Sub", 2): _sub,
    ("Mul", 2): _INTRINSIC_JETS["Mul"],
    ("Div", 2): _div,
    ("Equal", 2): _equal,
    ("SeedHash", 1): _seed_hash,
}


def install_planchez_jets() -> None:
    """Register planchez's jet table."""
    for (name, arity), fn in PLANCHEZ_JETS.items():
        register_jet(name, arity, fn)


def install_intrinsic_jets() -> None:
    """Register planchez's table and native code for every law in
    :mod:`marduk.v1.intrinsics`."""
    from .intrinsics import ARITY
    install_planchez_jets()
    for name, fn in _INTRINSIC_JETS.items():
        register_jet(name, ARITY[name], fn)
