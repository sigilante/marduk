"""Seeds: the serialised form of a PLAN v1 pin, and its hash.

A transcription of ``seed.md`` ("Seed: the serialisation format for PLAN
pins", first version).  A seed is the subpin table, a natural holding the
SHA-256 hashes of the pins the contents reach without passing through
another pin, then the contents.  A pin's identity is the SHA-256 of its
seed.

A seed holds a value in normal form.  ``seed.md`` does not yet say so
(Ben, December 2026: it should), but it is what makes the following
checks right; planchez's ``plan/seed.sls`` makes the same ones:

* the decoder rejects a closure whose head is itself a closure, and one
  with as many items as its head's arity or more.  Such a closure would
  be a pending call, a computation rather than data.  Every other shape a
  seed can spell is already normal, so this is the whole of the rule;
* the encoder normalises the pin first.  The rules never build such a
  closure, but the notation can (``f[x]`` with ``f`` of arity 1), and
  normalising leaves it as it is, so the encoder crashes on one rather
  than write a seed the decoder rejects;
* the decoder requires the subpins to be referred to first in table
  order, which the canonical walk guarantees, and each to be listed once.

A pin's hash is recorded on the pin node (``Node.z``) the first time it is
computed, which is safe because the hash is of the pin's normal form,
which never changes.  Both directions use explicit stacks, so values and
pins nested to any depth can be written, read and hashed; a seed larger
than :data:`MAX_SEED_BYTES` (possible when a value shares its parts)
stops with :class:`~marduk.v1.core.PlanTooDeep`.
"""

from __future__ import annotations

import hashlib
from typing import Sequence

from . import core
from .core import Node, PlanCrash, LAW, PIN, CLO

__all__ = ["seed", "pin_hash", "subpins", "unseed", "table_hashes"]


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _nat_bytes(n: int) -> bytes:
    return n.to_bytes((n.bit_length() + 7) // 8, "little")


def _put_nat(out: bytearray, n: int) -> None:
    if n < 128:
        out.append(0x80 | n)
        return
    bs = _nat_bytes(n)
    if len(bs) <= 32:
        out.append(0x20 | (len(bs) - 1))
    else:
        lb = _nat_bytes(len(bs))
        if len(lb) > 8:
            raise ValueError("seed: natural too large to encode")
        out.append(0x08 | (len(lb) - 1))
        out += lb
    out += bs


def _small(x, lo: int, hi: int) -> bool:
    return type(x) is int and lo <= x <= hi


#: The largest seed :func:`seed` will write, in bytes.  A seed spells
#: out a value as a tree, so a value that shares its parts can have a
#: seed exponentially larger than the value; past this size writing one
#: stops with :class:`PlanTooDeep`, a limit of this implementation.
MAX_SEED_BYTES = 1 << 30


def _value_at_rest(x):
    """``x`` with indirections followed.  A normal value has nothing else,
    and no closure that is a pending call: one headed by a closure, or
    with as many items as its head's arity or more.  The notation can
    build those, but no seed holds one (the decoder rejects it), so
    writing one crashes."""
    x = core.deref(x)
    if type(x) is Node:
        k = x.k
        if k == CLO:
            h = core.deref(x.x)
            ar = core.arity(h)
            if (type(h) is Node and h.k == CLO) or (ar > 0 and len(x.y) >= ar):
                raise PlanCrash(("seed: closure not in normal form", x))
        elif k not in (LAW, PIN):
            raise PlanCrash(("seed: not a normal value", x))
    return x


def _direct_pins(x) -> list[Node]:
    """The pins ``x`` reaches without passing through another, in the
    order first met (head, then items; arity, then name, then body), each
    node once."""
    seen: set[int] = set()
    out: list[Node] = []
    stack = [x]
    while stack:
        v = _value_at_rest(stack.pop())
        if type(v) is int or id(v) in seen:
            continue
        seen.add(id(v))
        if v.k == PIN:
            out.append(v)
        elif v.k == LAW:
            stack.extend((v.z, v.y, v.x))
        else:
            stack.extend(reversed(v.y))
            stack.append(v.x)
    return out


def _subpins_hashed(x) -> list[Node]:
    """:func:`_direct_pins`, once each by hash; their hashes are known."""
    seen: set[bytes] = set()
    out: list[Node] = []
    for q in _direct_pins(x):
        if q.z not in seen:
            seen.add(q.z)
            out.append(q)
    return out


def _put_node(out: bytearray, x, index: dict[bytes, int]) -> None:
    stack = [x]
    while stack:
        if len(out) > MAX_SEED_BYTES:
            raise core.PlanTooDeep("seed: larger than MAX_SEED_BYTES")
        v = _value_at_rest(stack.pop())
        if type(v) is int:
            _put_nat(out, v)
        elif v.k == CLO:
            k, h = len(v.y), core.deref(v.x)
            out.append(0x40 | ((k if k <= 7 else 0) << 3)
                       | (h + 1 if _small(h, 0, 6) else 0))
            if k > 7:
                _put_nat(out, k)
            stack.extend(reversed(v.y))
            if not _small(h, 0, 6):
                stack.append(h)
        elif v.k == LAW:
            a = core.deref(v.x)
            if _small(a, 1, 15):
                out.append(0x10 | a)
                stack.extend((v.z, v.y))
            else:
                out.append(0x10)
                stack.extend((v.z, v.y, a))
        else:
            i = index[v.z]
            if i <= 6:
                out.append(i + 1)
            else:
                out.append(0)
                _put_nat(out, i)


def _pin(p) -> Node:
    p = core.deref(p)
    if type(p) is not Node or p.k != PIN:
        raise TypeError("seed: expected a pin")
    return p


def _encode(p: Node) -> bytes:
    """The seed of a normal pin whose subpins all have their hashes."""
    subs = _subpins_hashed(p.x)
    hashes = [s.z for s in subs]
    out = bytearray()
    _put_nat(out, int.from_bytes(b"".join(hashes) + b"\x01", "little"))
    _put_node(out, p.x, {h: i for i, h in enumerate(hashes)})
    return bytes(out)


def _hash_below(p: Node) -> None:
    """Give every pin that ``p`` reaches, ``p`` included, its hash,
    innermost first, with an explicit stack so that pins nested to any
    depth can be hashed."""
    stack = [p]
    active: set[int] = set()
    while stack:
        q = stack[-1]
        if q.z is not None:
            stack.pop()
            active.discard(id(q))
            continue
        core.norm(q)
        todo = [s for s in _direct_pins(q.x) if s.z is None]
        if todo:
            if id(q) in active:
                raise core.PlanDiverge("seed: a pin that contains itself")
            active.add(id(q))
            stack.extend(reversed(todo))
            continue
        q.z = hashlib.sha256(_encode(q)).digest()


def subpins(p) -> list[Node]:
    """The subpins of the pin ``p``, in the order of its seed's table.
    Normalises ``p`` in place, and records the hashes of the pins in it."""
    p = _pin(p)
    core.norm(p)
    for q in _direct_pins(p.x):
        _hash_below(q)
    return _subpins_hashed(p.x)


def seed(p) -> bytes:
    """The seed of the pin ``p``.  Normalises ``p`` in place first, and
    records the hashes of the pins in it."""
    p = _pin(p)
    core.norm(p)
    for q in _direct_pins(p.x):
        _hash_below(q)
    return _encode(p)


def pin_hash(p) -> bytes:
    """The SHA-256 of the pin's seed, recorded on the pin (``Node.z``) the
    first time it is asked for.  Normalises ``p`` in place."""
    p = _pin(p)
    if p.z is None:
        _hash_below(p)
    return p.z


# ---------------------------------------------------------------------------
# Reading.  Every seed that is not canonical crashes.  The tests have a
# rejection case for each rule of seed.md; agreement with planchez was
# checked once (December 2026, some 10,000 fuzzed seeds) by a harness that
# is not in this repository.
# ---------------------------------------------------------------------------

def table_hashes(bs: bytes) -> list[bytes]:
    """The hashes in a seed's subpin table, read before anything else.
    Crashes unless the table is canonical: written as ``1`` when empty,
    otherwise as a large natural ending in a byte 1, holding distinct
    hashes."""
    if not bs:
        raise PlanCrash("seed: empty")
    tag = bs[0]
    if tag == 0x81:
        return []
    if not 0x08 <= tag < 0x10:
        raise PlanCrash("seed: bad table")
    w = (tag & 7) + 1
    if 1 + w > len(bs) or bs[w] == 0:
        raise PlanCrash("seed: bad table")
    n = int.from_bytes(bs[1:1 + w], "little")
    base = 1 + w
    if not (32 < n and base + n <= len(bs) and (n - 1) % 32 == 0
            and bs[base + n - 1] == 1):
        raise PlanCrash("seed: bad table")
    hs = [bs[base + 32 * i: base + 32 * i + 32] for i in range((n - 1) // 32)]
    if len(set(hs)) != len(hs):
        raise PlanCrash("seed: a subpin listed twice")
    return hs


def unseed(subs: Sequence[Node], bs: bytes) -> Node:
    """The pin whose seed is ``bs``, given its subpins in table order."""
    subs = [_pin(s) for s in subs]
    pos = 0
    used = 0
    n = len(bs)

    def byte() -> int:
        nonlocal pos
        if pos >= n:
            raise PlanCrash("seed: truncated")
        b = bs[pos]
        pos += 1
        return b

    def exact(k: int) -> int:
        nonlocal pos
        if pos + k > n:
            raise PlanCrash("seed: truncated")
        r = bs[pos:pos + k]
        pos += k
        if r[-1] == 0:
            raise PlanCrash("seed: padding")
        return int.from_bytes(r, "little")

    def nat_after(tag: int) -> int:
        if tag >= 0x80:
            return tag & 0x7F
        if tag >= 0x20:
            k = (tag & 0x1F) + 1
            v = exact(k)
            if k == 1 and v < 128:
                raise PlanCrash("seed: not canonical")
            return v
        k = exact((tag & 7) + 1)
        if k <= 32:
            raise PlanCrash("seed: not canonical")
        return exact(k)

    def is_nat_tag(tag: int) -> bool:
        return tag >= 0x80 or 0x20 <= tag < 0x40 or 0x08 <= tag < 0x10

    def nat_node() -> int:
        tag = byte()
        if not is_nat_tag(tag):
            raise PlanCrash("seed: expected a natural")
        return nat_after(tag)

    def subpin(tag: int) -> Node:
        nonlocal used
        if tag == 0:
            i = nat_node()
            if i <= 6:
                raise PlanCrash("seed: not canonical")
        else:
            i = tag - 1
        if i >= len(subs):
            raise PlanCrash("seed: no such subpin")
        if i == used:
            used += 1
        elif i > used:
            raise PlanCrash("seed: subpins out of order")
        return subs[i]

    def check_closure(h, k: int) -> None:
        ar = core.arity(h)
        if ar > 0 and k >= ar:
            raise PlanCrash("seed: closure not in normal form")

    def node():
        """One value, read with an explicit stack, so that the decoder
        reads back a seed of any depth the encoder writes.  A frame is
        ``[kind, values, wanted, first]``: the values read so far for a
        closure (head, then items) or a law (arity, name, body), how many
        it needs, and whether the next value read is its written-out head
        or arity, which has a canonical-form check of its own."""
        stack: list[list] = []
        while True:
            tag = byte()
            if is_nat_tag(tag):
                x = nat_after(tag)
            elif tag >= 0x40:                   # closure
                sss, ttt = (tag >> 3) & 7, tag & 7
                if sss == 0:
                    k = nat_node()
                    if k <= 7:
                        raise PlanCrash("seed: not canonical")
                else:
                    k = sss
                if ttt == 0:
                    stack.append(["clo", [], 1 + k, True])
                else:
                    check_closure(ttt - 1, k)
                    stack.append(["clo", [ttt - 1], 1 + k, False])
                continue
            elif tag >= 0x10:                   # law
                if tag & 15 == 0:
                    stack.append(["law", [], 3, True])
                else:
                    stack.append(["law", [tag & 15], 3, False])
                continue
            else:
                x = subpin(tag)
            # x is a value: give it to the frames waiting for it.
            while True:
                if not stack:
                    return x
                fr = stack[-1]
                if fr[3]:
                    fr[3] = False
                    if fr[0] == "clo":
                        if _small(x, 0, 6) or (type(x) is Node and x.k == CLO):
                            raise PlanCrash("seed: bad closure head")
                        check_closure(x, fr[2] - 1)
                    elif _small(x, 1, 15):
                        raise PlanCrash("seed: not canonical")
                fr[1].append(x)
                if len(fr[1]) < fr[2]:
                    break
                stack.pop()
                vs = fr[1]
                x = core._clo(vs[0], vs[1:]) if fr[0] == "clo" \
                    else core.law(vs[0], vs[1], vs[2])

    table = _nat_bytes(nat_node())
    k = len(subs)
    if not (table and table[-1] == 1 and len(table) - 1 == 32 * k):
        raise PlanCrash("seed: table does not match the subpins")
    for i, s in enumerate(subs):
        if table[32 * i: 32 * i + 32] != pin_hash(s):
            raise PlanCrash("seed: subpin hash mismatch")
    if len({pin_hash(s) for s in subs}) != k:
        raise PlanCrash("seed: a subpin listed twice")
    x = core._guard(node)
    if pos != n:
        raise PlanCrash("seed: trailing bytes")
    if used != k:
        raise PlanCrash("seed: unused subpins")
    p = Node(PIN, x)
    p.z = hashlib.sha256(bs).digest()
    return p
