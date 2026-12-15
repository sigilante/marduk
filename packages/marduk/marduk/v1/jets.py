"""Native code for pinned v1 laws.

The spec allows an implementation to "replace any pinned law with its own
code ... as long as the result is identical" (Conformance).  A jet is a
Python function registered against one pinned law, by identity.  When a
saturated call's head is that pin, :func:`marduk.v1.core._call` runs the
function on the unevaluated arguments instead of the law's body.

Jets are a speed mechanism, never a correctness one: the law is the
definition.  ``set_jets(False)`` turns every jet off so that the spec
path runs, which is how the differential tests check each jet.

The default table, :func:`install_intrinsic_jets`, covers
:mod:`marduk.v1.intrinsics`.
"""

from __future__ import annotations

from typing import Callable

from . import core
from .core import Node, PlanCrash, CLO, PIN, LAW, deref, nat
from .core import _eval

__all__ = [
    "register_jet", "unregister_jet", "set_jets", "jets_enabled",
    "install_intrinsic_jets",
]

# id(pin) -> (pin, fn).  The pin is kept so that its id cannot be reused.
_REGISTRY: dict[int, tuple[Node, Callable]] = {}
_ENABLED = True


def _sync() -> None:
    core._JETS = {k: fn for k, (_, fn) in _REGISTRY.items()} if _ENABLED else {}


def register_jet(p: Node, fn: Callable) -> None:
    """Run ``fn(*args)`` in place of the pinned law ``p``.  ``fn`` gets the
    arguments unevaluated and must return the value the law would."""
    p = deref(p)
    inner = deref(p.x) if type(p) is Node and p.k == PIN else None
    if not (type(inner) is Node and inner.k == LAW):
        raise TypeError("register_jet: expected a pinned law")
    _REGISTRY[id(p)] = (p, fn)
    _sync()


def unregister_jet(p: Node) -> None:
    _REGISTRY.pop(id(deref(p)), None)
    _sync()


def set_jets(enabled: bool) -> None:
    global _ENABLED
    _ENABLED = bool(enabled)
    _sync()


def jets_enabled() -> bool:
    return _ENABLED


# ---------------------------------------------------------------------------
# Intrinsic jets
# ---------------------------------------------------------------------------

# Identical results include crashes and divergence, so each jet evaluates
# the arguments its law evaluates, in the same order.  Sub, Div, Mod and
# Rsh look at their second argument first.

def _n(x) -> int:
    return nat(_eval(x))


def _sub(x, y):
    b = _n(y)
    return max(_n(x) - b, 0)


def _rsh(x, n):
    k = _n(n)
    return _n(x) >> k


def _div(x, y):
    b = _n(y)
    if b == 0:
        raise PlanCrash("Div: division by zero")
    return _n(x) // b


def _mod(x, y):
    b = _n(y)
    if b == 0:
        raise PlanCrash("Mod: division by zero")
    return _n(x) % b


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
    "Bex": lambda n: 1 << _n(n),
    "Lsh": lambda x, n: _n(x) << _n(n),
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


def install_intrinsic_jets() -> None:
    """Register native code for every law in :mod:`marduk.v1.intrinsics`."""
    from .intrinsics import INTRINSICS
    for name, p in INTRINSICS.items():
        register_jet(p, _INTRINSIC_JETS[name])
