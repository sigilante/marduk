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
* the encoder normalises the pin first, so it never writes one;
* the decoder requires the subpins to be referred to first in table
  order, which the canonical walk guarantees.

A pin's hash is cached on the pin node (``Node.z``), which is safe because
the hash is of the pin's normal form, which never changes.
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


def _value_at_rest(x):
    """``x`` with indirections followed; a normal value has nothing else."""
    x = core.deref(x)
    if type(x) is Node and x.k not in (LAW, PIN, CLO):
        raise PlanCrash(("seed: not a normal value", x))
    return x


def _walk_subpins(x) -> list[Node]:
    """The pins ``x`` reaches without passing through another, in the order
    first met (head, then items; arity, then name, then body), each once
    by hash."""
    seen: set[bytes] = set()
    out: list[Node] = []
    stack = [x]
    while stack:
        v = _value_at_rest(stack.pop())
        if type(v) is int:
            continue
        if v.k == PIN:
            h = pin_hash(v)
            if h not in seen:
                seen.add(h)
                out.append(v)
        elif v.k == LAW:
            stack.extend((v.z, v.y, v.x))
        else:
            stack.extend(reversed(v.y))
            stack.append(v.x)
    return out


def _put_node(out: bytearray, x, index: dict[bytes, int]) -> None:
    stack = [x]
    while stack:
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
            i = index[pin_hash(v)]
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


def subpins(p) -> list[Node]:
    """The subpins of the pin ``p``, in the order of its seed's table."""
    p = _pin(p)
    core.norm(p)
    return _walk_subpins(p.x)


def seed(p) -> bytes:
    """The seed of the pin ``p``, which is normalised first."""
    p = _pin(p)
    core.norm(p)
    subs = _walk_subpins(p.x)
    hashes = [pin_hash(s) for s in subs]
    out = bytearray()
    _put_nat(out, int.from_bytes(b"".join(hashes) + b"\x01", "little"))
    _put_node(out, p.x, {h: i for i, h in enumerate(hashes)})
    return bytes(out)


def pin_hash(p) -> bytes:
    """The SHA-256 of the pin's seed, cached on the pin."""
    p = _pin(p)
    if p.z is None:
        p.z = hashlib.sha256(seed(p)).digest()
    return p.z


# ---------------------------------------------------------------------------
# Reading.  Every seed that is not canonical crashes.
# ---------------------------------------------------------------------------

def table_hashes(bs: bytes) -> list[bytes]:
    """The hashes in a seed's subpin table, read before anything else."""
    if not bs:
        raise PlanCrash("seed: empty")
    tag = bs[0]
    if tag == 0x81:
        return []
    if not 0x08 <= tag < 0x10:
        raise PlanCrash("seed: bad table")
    w = (tag & 7) + 1
    if 1 + w > len(bs):
        raise PlanCrash("seed: bad table")
    n = int.from_bytes(bs[1:1 + w], "little")
    if not (1 + w + n <= len(bs) and (n - 1) % 32 == 0):
        raise PlanCrash("seed: bad table")
    base = 1 + w
    return [bs[base + 32 * i: base + 32 * i + 32] for i in range((n - 1) // 32)]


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

    def node():
        nonlocal used
        tag = byte()
        if is_nat_tag(tag):
            return nat_after(tag)
        if tag >= 0x40:                         # closure
            sss, ttt = (tag >> 3) & 7, tag & 7
            if sss == 0:
                k = nat_node()
                if k <= 7:
                    raise PlanCrash("seed: not canonical")
            else:
                k = sss
            if ttt == 0:
                h = node()
                if _small(h, 0, 6) or (type(h) is Node and h.k == CLO):
                    raise PlanCrash("seed: bad closure head")
            else:
                h = ttt - 1
            ar = core.arity(h)
            if ar > 0 and k >= ar:
                raise PlanCrash("seed: closure not in normal form")
            return core._clo(h, [node() for _ in range(k)])
        if tag >= 0x10:                         # law
            if tag & 15 == 0:
                a = node()
                if _small(a, 1, 15):
                    raise PlanCrash("seed: not canonical")
            else:
                a = tag & 15
            m = node()
            b = node()
            return core.law(a, m, b)
        # pin reference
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

    table = _nat_bytes(nat_node())
    k = len(subs)
    if not (table and table[-1] == 1 and len(table) - 1 == 32 * k):
        raise PlanCrash("seed: table does not match the subpins")
    for i, s in enumerate(subs):
        if table[32 * i: 32 * i + 32] != pin_hash(s):
            raise PlanCrash("seed: subpin hash mismatch")
    x = core._guard(node)
    if pos != n or used != k:
        raise PlanCrash("seed: trailing bytes or unused subpins")
    p = Node(PIN, x)
    p.z = hashlib.sha256(bs).digest()
    return p
