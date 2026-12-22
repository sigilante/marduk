"""Arithmetic and introspection as ordinary PLAN v1 laws.

PLAN v1 has five primops (Pin, Law, Force, Inc, Elim).  The named
operations that Reaver dispatches through opcode 66 (``Add``, ``Eq``,
``Hd`` ...) are here written as pinned laws over those five, so that a
v1 program can use them with nothing beyond the spec.  The arithmetic
laws (``Dec`` to ``Rsh`` below) read every argument with ``nat``
(anything not a natural counts as 0), and evaluate all their arguments,
left to right, before anything else.  The introspection laws (``Type``
to ``Unpin``) evaluate their one argument to weak head normal form, and
``Seq`` its first.  The names come from Reaver's ``op 66``.  Where
planchez's jet table has the same name (``Add``, ``Sub``, ``Mul``,
``Div``), the meaning is planchez's, since a runtime matches jets by name
and arity and so each name can have one meaning only.  That is why
``Div`` by 0 gives 0 here, where Reaver crashes; ``Mod`` by 0 gives its
first argument to match, where Reaver's (Haskell's ``mod``) crashes too:

==========  =====  ==================================================
name        arity  result
==========  =====  ==================================================
Dec         1      nat x - 1, or 0
Add         2      nat x + nat y
Sub         2      nat x - nat y, or 0 if that is negative
Mul         2      nat x * nat y
Div         2      nat x // nat y, or 0 if nat y is 0
Mod         2      nat x mod nat y, or nat x if nat y is 0
Eq          2      1 if nat x == nat y, else 0
Cmp         2      0, 1 or 2 as nat x is less than, equal to or above nat y
Bex         1      2 ** nat n
Lsh         2      nat x * 2 ** nat n
Rsh         2      nat x // 2 ** nat n
Type        1      0 nat, 1 pin, 2 law, 3 closure
IsNat       1      1 if x is a natural, else 0   (IsPin, IsLaw, IsApp alike)
Hd          1      the head of a closure; any other value itself
Sz          1      a closure's number of arguments; otherwise 0
Unpin       1      a pin's contents; otherwise 0
Seq         2      evaluates x to WHNF, then returns y
==========  =====  ==================================================

Reaver's ``Trace`` has no v1 form: v1 has no I/O.

The laws are written for clarity, not speed: ``Add`` takes time linear in
its first argument, and ``Mul``, ``Div`` and the shifts are far slower.
A runtime is expected to replace them with native code, as the spec's
"Conformance" section allows ("It may replace any pinned law with its own
code ... as long as the result is identical"), which
:mod:`marduk.v1.jets` does.  Each of ``Dec`` to ``Bex`` takes its
arguments through a memo, ``(1 x)``, so that by-name evaluation does not
recompute them; ``Lsh`` and ``Rsh`` pass theirs straight to ``Mul`` and
``Div``, which do.
"""

from __future__ import annotations

from .core import data, law, pin, primop, Node

__all__ = ["INTRINSICS", "ARITY", "by_name"]

_PIN, _LAW, _FORCE, _INC, _ELIM = (primop(t) for t in range(5))


def _name(s: str) -> int:
    return int.from_bytes(s.encode(), "little")


# Body-building shorthands; see "Instantiating a law body".
def q(x):                 # (0 x): the constant x
    return data(0, x)


def call(f, *xs):         # (0 f x ..): a call
    return data(0, f, *xs)


def memo(x):              # (1 x): x by need
    return data(1, x)


def lets(*ds_and_r):      # (1 d .. r): a let table
    return data(1, *ds_and_r)


def elim(p, l, a, z, m, o):
    """``elim 0 p l a z m o`` as a call inside a law body."""
    return call(q(_ELIM), q(0), p, l, a, z, m, o)


def _law(arity: int, name: str, body) -> Node:
    return pin(law(arity, _name(name), body))


def _const(arity: int, value) -> Node:
    """A law of ``arity`` arguments that ignores them and returns
    ``value``; ``value`` is a constant, not a variable."""
    return _law(arity, f"K{arity}", q(value))


def _keep(arity: int) -> Node:
    """``keep x _ ..``: a law of ``arity`` arguments returning its first."""
    return _law(arity, f"Keep{arity}", 1)


K1_0, K2_0, K3_0 = _const(1, 0), _const(2, 0), _const(3, 0)
K1_1 = _const(1, 1)
KEEP2, KEEP3, KEEP4 = _keep(2), _keep(3), _keep(4)
IDENT = _law(1, "Ident", 1)

# seq x y: evaluate x, then return y, whatever x is
SEQ = _law(2, "Seq", elim(call(q(KEEP2), 2), call(q(KEEP4), 2), call(q(KEEP3), 2),
                          2, call(q(KEEP2), 2), 1))

# A natural for any value: elim's m gets n-1, and Inc gives back n.
TONAT = _law(1, "ToNat", elim(q(K1_0), q(K3_0), q(K2_0), q(0), q(_INC), 1))

# --- cores: both arguments already naturals ------------------------------
# Variables in each body: 0 is the law itself, then its arguments.

# add a b: a = 0 -> b; a = k+1 -> inc (add k b)
_ADD_STEP = _law(3, "AddStep", call(q(_INC), call(1, 3, 2)))   # add b k
ADD_C = _law(2, "AddC", elim(q(0), q(0), q(0), 2, call(q(_ADD_STEP), 0, 2), 1))

# sub a b: b = 0 -> a; b = k+1 -> sub (dec a) k
DEC = _law(1, "Dec", elim(q(K1_0), q(K3_0), q(K2_0), q(0), q(IDENT), 1))
_SUB_STEP = _law(3, "SubStep", call(1, memo(call(q(DEC), 2)), 3))  # sub a k
SUB_C = _law(2, "SubC", elim(q(0), q(0), q(0), 1, call(q(_SUB_STEP), 0, 1), 2))

# mul a b: a = 0 -> 0, after evaluating b (Mul evaluates both);
# a = k+1 -> add b (mul k b)
_ZERO_AFTER = _law(1, "ZeroAfter", elim(q(0), q(0), q(0), q(0), q(K1_0), 1))
_MUL_STEP = _law(3, "MulStep", call(q(ADD_C), 2, call(1, 3, 2)))  # mul b k
MUL_C = _law(2, "MulC", elim(q(0), q(0), q(0), call(q(_ZERO_AFTER), 2), call(q(_MUL_STEP), 0, 2), 1))

# iszero b
ISZERO = _law(1, "IsZero", elim(q(0), q(0), q(0), q(1), q(K1_0), 1))

# eq a b: a = 0 -> iszero b; a = k+1 -> (b = 0 -> 0; b = j+1 -> eq k j)
_EQ_STEP = _law(3, "EqStep",                                       # eq b k
                elim(q(0), q(0), q(0), q(0), call(1, 3), 2))
EQ_C = _law(2, "EqC", elim(q(0), q(0), q(0), call(q(ISZERO), 2),
                           call(q(_EQ_STEP), 0, 2), 1))

# cmp a b: a = 0 -> (b = 0 -> 1; else 0); a = k+1 -> (b = 0 -> 2; b = j+1 -> cmp k j)
_CMP_ZERO = _law(1, "CmpZero", elim(q(0), q(0), q(0), q(1), q(K1_0), 1))
_CMP_STEP = _law(3, "CmpStep",                                     # cmp b k
                 elim(q(0), q(0), q(0), q(2), call(1, 3), 2))
CMP_C = _law(2, "CmpC", elim(q(0), q(0), q(0), call(q(_CMP_ZERO), 2),
                             call(q(_CMP_STEP), 0, 2), 1))

# div a b: b = 0 -> 0; a < b -> 0; else inc (div (sub a b) b)
_DIV_MORE = _law(4, "DivMore",                                     # div a b _
                 call(q(_INC), call(1, memo(call(q(SUB_C), 2, 3)), 3)))
_DIV_NZ = _law(4, "DivNz",                                         # div a b _
               elim(q(0), q(0), q(0), q(0), call(q(_DIV_MORE), 1, 2, 3),
                    call(q(CMP_C), 2, 3)))
DIV_C = _law(2, "DivC", elim(q(0), q(0), q(0), q(0),
                             call(q(_DIV_NZ), 0, 1, 2), 2))

# mod a b = sub a (mul (div a b) b)
MOD_C = _law(2, "ModC", call(q(SUB_C), 1,
                             call(q(MUL_C), call(q(DIV_C), 1, 2), 2)))

# bex n: n = 0 -> 1; n = k+1 -> let x = bex k in add x x
_BEX_STEP = _law(2, "BexStep",                                     # bex k
                 lets(memo(call(1, 2)), call(q(ADD_C), 3, 3)))
BEX_C = _law(1, "BexC", elim(q(0), q(0), q(0), q(1), call(q(_BEX_STEP), 0), 1))


def _wrap(name: str, arity: int, core: Node) -> Node:
    """The public law::

        op x y = a := (1 (tonat x)); b := (1 (tonat y)); seq a (seq b (core a b))

    so the arguments are evaluated left to right before ``core`` runs,
    whatever order ``core`` looks at them in."""
    slots = list(range(arity + 1, 2 * arity + 1))
    ds = [memo(call(q(TONAT), i)) for i in range(1, arity + 1)]
    r = call(q(core), *slots)
    for v in reversed(slots):
        r = call(q(SEQ), v, r)
    return _law(arity, name, lets(*ds, r))


ADD = _wrap("Add", 2, ADD_C)
SUB = _wrap("Sub", 2, SUB_C)
MUL = _wrap("Mul", 2, MUL_C)
DIV = _wrap("Div", 2, DIV_C)
MOD = _wrap("Mod", 2, MOD_C)
EQ = _wrap("Eq", 2, EQ_C)
CMP = _wrap("Cmp", 2, CMP_C)
BEX = _wrap("Bex", 1, BEX_C)
DEC_PUB = _wrap("Dec", 1, DEC)
LSH = _law(2, "Lsh", call(q(MUL), 1, call(q(BEX), 2)))
RSH = _law(2, "Rsh", call(q(DIV), 1, call(q(BEX), 2)))

# --- introspection --------------------------------------------------------

TYPE = _law(1, "Type", elim(q(_const(1, 1)), q(_const(3, 2)), q(_const(2, 3)),
                            q(0), q(K1_0), 1))
IS_NAT = _law(1, "IsNat", elim(q(K1_0), q(K3_0), q(K2_0), q(1), q(K1_1), 1))
IS_PIN = _law(1, "IsPin", elim(q(K1_1), q(K3_0), q(K2_0), q(0), q(K1_0), 1))
IS_LAW = _law(1, "IsLaw", elim(q(K1_0), q(_const(3, 1)), q(K2_0), q(0), q(K1_0), 1))
IS_APP = _law(1, "IsApp", elim(q(K1_0), q(K3_0), q(_const(2, 1)), q(0), q(K1_0), 1))

# hd x: a closure h[*ys y] -> hd h[*ys]; anything else -> x
_HD_STEP = _law(3, "HdStep", call(1, 2))                           # hd init _
HD = _law(1, "Hd", elim(call(q(KEEP2), 1), call(q(_law(4, "Keep4", 1)), 1),
                        call(q(_HD_STEP), 0), 1, call(q(KEEP2), 1), 1))

# sz x: a closure h[*ys y] -> inc (sz h[*ys]); anything else -> 0
_SZ_STEP = _law(3, "SzStep", call(q(_INC), call(1, 2)))            # sz init _
SZ = _law(1, "Sz", elim(q(K1_0), q(K3_0), call(q(_SZ_STEP), 0), q(0), q(K1_0), 1))

UNPIN = _law(1, "Unpin", elim(q(IDENT), q(K3_0), q(K2_0), q(0), q(K1_0), 1))


#: Public intrinsics by Reaver name.
INTRINSICS: dict[str, Node] = {
    "Dec": DEC_PUB, "Add": ADD, "Sub": SUB, "Mul": MUL, "Div": DIV,
    "Mod": MOD, "Eq": EQ, "Cmp": CMP, "Bex": BEX, "Lsh": LSH, "Rsh": RSH,
    "Type": TYPE, "IsNat": IS_NAT, "IsPin": IS_PIN, "IsLaw": IS_LAW,
    "IsApp": IS_APP, "Hd": HD, "Sz": SZ, "Unpin": UNPIN, "Seq": SEQ,
}

ARITY: dict[str, int] = {
    "Dec": 1, "Add": 2, "Sub": 2, "Mul": 2, "Div": 2, "Mod": 2, "Eq": 2,
    "Cmp": 2, "Bex": 1, "Lsh": 2, "Rsh": 2, "Type": 1, "IsNat": 1,
    "IsPin": 1, "IsLaw": 1, "IsApp": 1, "Hd": 1, "Sz": 1, "Unpin": 1,
    "Seq": 2,
}


def by_name(name: str) -> Node:
    return INTRINSICS[name]
