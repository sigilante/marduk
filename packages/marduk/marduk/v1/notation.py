"""The ``.plan`` program notation, as ``planspec`` and planchez read and
print it, over :mod:`marduk.v1.core`.

A file is a sequence of items, separated by blanks and comments (from
``'`` to the end of the line).  Units written with no blank between them
form a clump.  In values, ``(f x ..)`` is a call by name, ``[x ..]`` a
closure headed by 0, ``f[x ..]`` a closure headed by ``f``, ``#x`` a pin,
``&x`` a memo and ``?`` a hole.  A literal law ``{a m b}`` is made by
primop 1.

A program is a list of commands:

* ``name=value`` binds a lower-case name;
* ``R[x ..]==>want`` runs the rule ``R`` on the arguments and compares
  the result's printed form with ``want``'s, where ``CRASH[]`` stands for
  a crash.  ``E`` evaluates to weak head normal form and ``F`` normalises;
  ``SEED`` and ``PINHASH`` give a pin's seed and hash as naturals, and
  ``UNSEED`` reads a seed with no subpins back into a pin.

This is a transcription of planchez's ``plan/notation.sls`` (December
2026), and prints values the same way, laid out in 80 columns.  The
tests compare ``rules.plan``'s output line for line with planspec's;
agreement with planchez on some 260 generated seed programs was checked
once (December 2026) by a harness that is not in this repository.
Known differences:

* outcomes the rules do not have are printed as ``DIVERGE[]`` and
  ``TOODEEP[]``, so that a program expecting a value or a crash fails on
  them rather than passing, where planchez would run on;
* ``SEED`` of a pin holding a closure that is a pending call (which only
  the notation can build, as ``f[x]`` with ``f`` of arity 1) crashes
  here, where planchez writes a seed its own decoder rejects;
* a definition that never finishes stops the run (``stopped``), as one
  that crashes does in both.

Every entry point reports nesting too deep for Python's stack as
:class:`PlanTooDeep`.  The 80-column layout indents each level of a
value by four, so laying out deeply nested data takes time and space
quadratic in its depth, as in planchez; only failing and bare commands
are laid out.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from . import core
from .core import (Node, PlanCrash, PlanDiverge, PlanTooDeep,
                   LAW, PIN, CLO, THK, MEMO, HOLE, IND)

__all__ = ["read_items", "show_value", "pretty_value", "run_program", "run_text",
           "ProgramResult", "BadSyntax"]


class BadSyntax(Exception):
    pass


# ---------------------------------------------------------------------------
# Reading.  The text is bytes, one character each (Latin-1).
# ---------------------------------------------------------------------------

def _word(c: str) -> bool:
    return c == "_" or "a" <= c <= "z" or "A" <= c <= "Z"


def _digit(c: str) -> bool:
    return "0" <= c <= "9"


def _space(c: str) -> bool:
    return c <= " "


_PUNCT = set("'\"()[]{}")


def _rune(c: str) -> bool:
    return not (_space(c) or c in _PUNCT or _word(c) or _digit(c))


def _unlimited(f, x):
    """``f(x)`` without Python's limit on decimal conversions (3.11+)."""
    get = getattr(sys, "get_int_max_str_digits", None)
    if get is None:
        return f(x)
    old = get()
    sys.set_int_max_str_digits(0)
    try:
        return f(x)
    finally:
        sys.set_int_max_str_digits(old)


def _text_nat(s: str) -> int:
    return int.from_bytes(s.encode("latin-1"), "little")


# Items: ("num", n) ("word", s) ("str", n) ("rune", s) ("nest", c, items)
# ("juxt", units)

def _skip_while(src: str, p, i: int) -> int:
    n = len(src)
    while i < n and p(src[i]):
        i += 1
    return i


def _skip_blank(src: str, i: int) -> int:
    n = len(src)
    while i < n:
        if _space(src[i]):
            i += 1
        elif src[i] == "'":
            i = _skip_while(src, lambda c: c != "\n", i)
        else:
            break
    return i


def _unit(src: str, i: int):
    c = src[i]
    if _digit(c):
        j = _skip_while(src, _digit, i)
        return ("num", _unlimited(int, src[i:j])), j
    if _word(c):
        j = _skip_while(src, _word, i)
        return ("word", src[i:j]), j
    if c == '"':
        close = _skip_while(src, lambda c: c != '"', i + 1)
        return ("str", _text_nat(src[i + 1:close])), min(close + 1, len(src))
    if c in "([{":
        items, j = _sequence(src, True, i + 1)
        return ("nest", c, [it[0] for it in items]), j
    j = _skip_while(src, _rune, i)
    return ("rune", src[i:j]), j


def _sequence(src: str, nested: bool, i: int):
    """The items from ``i``, each with its start and stop: up to the end,
    or, when nested, up to and past a closer.  At the top, a closer ends
    a clump."""
    n = len(src)
    items: list = []
    clump = None          # [units, start, stop]

    def flush():
        nonlocal clump
        if clump is not None:
            us = clump[0]
            items.append((us[0] if len(us) == 1 else ("juxt", us),
                          clump[1], clump[2]))
            clump = None

    while True:
        j = _skip_blank(src, i)
        if j > i:
            flush()
        if j >= n:
            flush()
            return items, j
        if src[j] in ")]}":
            flush()
            if nested:
                return items, j + 1
            i = j + 1
            continue
        u, k = _unit(src, j)
        if clump is None:
            clump = [[u], j, k]
        else:
            clump[0].append(u)
            clump[2] = k
        i = k


def read_items(text: str):
    """The top-level items of a text, each with its source text.  The text
    ends at its first 0 byte."""
    end = text.find("\0")
    src = text if end < 0 else text[:end]
    items, _ = core._guard(_sequence, src, False, 0)
    return [(it[0], src[it[1]:it[2]]) for it in items]


def _units(item):
    return item[1] if item[0] == "juxt" else [item]


# ---------------------------------------------------------------------------
# Printing
# ---------------------------------------------------------------------------

def _show_natural(n: int) -> str:
    bs = n.to_bytes((n.bit_length() + 7) // 8, "little")
    if bs and all(32 <= b <= 126 and b != 34 for b in bs):
        return '"' + bs.decode("latin-1") + '"'
    return _unlimited(str, n)


def _wrap(s: str) -> str:
    return "(" + s + ")" if s and _rune(s[0]) else s


def _doc(x):
    """A value as a document, as planchez's ``value-doc`` builds it:
    ``("atom", s)``, ``("prefix", r, d)`` or ``("group", open, ds, close)``.
    A node that is its own ancestor is ``...``; a thunk is ``(..)``; an
    unevaluated memo is ``&(..)``; a hole is ``?``."""
    path: list[int] = []

    def doc(x):
        x = core.deref(x)
        if type(x) is int:
            return ("atom", _show_natural(x))
        if id(x) in path:
            return ("atom", "...")
        k = x.k
        if k == HOLE:
            return ("atom", "?")
        if k == MEMO:
            return ("prefix", "&", ("atom", "(..)"))
        if k == THK:
            return ("atom", "(..)")
        path.append(id(x))
        try:
            if k == LAW:
                return ("group", "{", [doc(y) for y in (x.x, x.y, x.z)], "}")
            if k == PIN:
                return ("prefix", "#", doc(x.x))
            if k == CLO:
                args = [doc(a) for a in x.y]
                h = core.deref(x.x)
                if h == 0:
                    return ("group", "[", args, "]")
                return ("group", _wrap(_flat(doc(h))) + "[", args, "]")
            return ("atom", "?")
        finally:
            path.pop()

    return core._guard(doc, x)


def _flat(d) -> str:
    if d[0] == "atom":
        return d[1]
    if d[0] == "prefix":
        return d[1] + _wrap(_flat(d[2]))
    return d[1] + " ".join(_flat(e) for e in d[2]) + d[3]


def _layout(base0, d, col: int) -> str:
    """The document laid out from a column, breaking groups that don't fit
    in 80 columns: each item on its own line, four in from the base."""
    f = _flat(d)
    base = col if base0 is None else base0
    if col + len(f) <= 80 or d[0] == "atom":
        return f
    if d[0] == "prefix":
        r, d2 = d[1], d[2]
        inner = _layout(base, d2, col + len(r))
        if inner and _rune(inner[0]):
            return r + _layout(base, ("group", "(", [d2], ")"), col + len(r))
        return r + inner
    if not d[2]:
        return f
    pad = " " * (base + 4)
    out = d[1]
    for e in d[2]:
        out += "\n" + pad + _layout(None, e, base + 4)
    return out + d[3]


def show_value(x) -> str:
    """A value on one line, as planchez's ``show-value`` prints it.
    :class:`PlanTooDeep` if it is nested too deeply to print."""
    return core._guard(lambda: _flat(_doc(x)))


def pretty_value(x, col: int = 0) -> str:
    """A value laid out from a column, as planchez's ``pretty-value``.
    :class:`PlanTooDeep` if it is nested too deeply to print."""
    return core._guard(lambda: _layout(None, _doc(x), col))


# ---------------------------------------------------------------------------
# Values in the notation
# ---------------------------------------------------------------------------

def _closure(f, xs):
    return f if not xs else core._clo(f, xs)


def _thunk(f, xs):
    return f if not xs else core._thunks(f, xs)


def _value(defs, item):
    return _value_of_units(defs, _units(item))


def _value_of_units(defs, us):
    if not us:
        raise BadSyntax("bad value")
    if len(us) == 1:
        return _value_of_unit(defs, us[0])
    if us[0][0] == "rune" and us[0][1] in ("#", "&"):
        x = _value_of_units(defs, us[1:])
        if us[0][1] == "#":
            return Node(PIN, core._eval(x))
        return Node(MEMO, x)
    f = _value_of_unit(defs, us[0])
    for u in us[1:]:
        if u[0] == "nest" and u[1] == "[":
            f = _closure(f, [_value(defs, i) for i in u[2]])
        else:
            raise BadSyntax("bad value")
    return f


def _value_of_unit(defs, u):
    kind = u[0]
    if kind in ("num", "str"):
        return u[1]
    if kind == "rune":
        if u[1] == "?":
            return Node(HOLE)
        raise BadSyntax("bad value")
    if kind == "word":
        if u[1] in defs:
            return defs[u[1]]
        raise BadSyntax("undefined " + u[1])
    if kind == "nest":
        items = [_value(defs, i) for i in u[2]]
        if u[1] == "(":
            if not items:
                raise BadSyntax("empty ()")
            return _thunk(items[0], items[1:])
        if u[1] == "[":
            return _closure(0, items)
        if len(items) == 3:
            a, m, b = (core._norm(i) for i in items)
            return Node(LAW, a, m, b)
        raise BadSyntax("bad value")
    raise BadSyntax("bad value")


# ---------------------------------------------------------------------------
# Running a program
# ---------------------------------------------------------------------------

def _upper(w: str) -> bool:
    return bool(w) and "A" <= w[0] <= "Z"


def _lower(w: str) -> bool:
    return not _upper(w) and w != "_"


def _one_pin(args):
    if len(args) == 1:
        p = core.deref(core._eval(args[0]))
        if type(p) is Node and p.k == PIN:
            return p
    raise PlanCrash("expected one pin")


def _call_rule(rule: str, args):
    from . import seed as _seed
    if rule == "E" and len(args) == 1:
        return core._eval(args[0])
    if rule == "F" and len(args) == 1:
        return core._norm(args[0])
    if rule == "SEED":
        return int.from_bytes(_seed.seed(_one_pin(args)), "little")
    if rule == "PINHASH":
        return int.from_bytes(_seed.pin_hash(_one_pin(args)), "little")
    if rule == "UNSEED" and len(args) == 1:
        n = core.nat(core._eval(args[0]))
        return _seed.unseed([], n.to_bytes((n.bit_length() + 7) // 8, "little"))
    raise BadSyntax("no rule " + rule)


_OUTCOMES = ((PlanCrash, "CRASH[]"), (PlanDiverge, "DIVERGE[]"),
             (PlanTooDeep, "TOODEEP[]"))


def _outcome(rule: str, args):
    """The result flat, for comparing, and a function that lays it out
    for display (only failures and bare commands need it)."""
    try:
        v = core._guard(_call_rule, rule, args)
        flat = show_value(v)
        return flat, lambda: pretty_value(v, 4)
    except (PlanCrash, PlanDiverge, PlanTooDeep) as e:
        for cls, text in _OUTCOMES:
            if isinstance(e, cls):
                return text, lambda: text
        raise


def _expected(defs, us) -> str:
    if (len(us) == 2 and us[0] == ("word", "CRASH")
            and us[1][0] == "nest" and us[1][1] == "["):
        return "CRASH[]"
    return show_value(core._guard(_value_of_units, defs, us))


@dataclass
class ProgramResult:
    passed: int
    failed: int
    lines: list[str]          # what planchez prints, one entry per command
    failures: list[str]       # the failing commands, with what they gave
    crashed: bool = False     # a crash outside a command's result
    #: What stopped the run before its end, outside a command's result:
    #: "crash" (as planchez stops), or "diverge" or "toodeep" (where
    #: planchez would run on); None if it ran to the end.
    stopped: str | None = None

    @property
    def ok(self) -> bool:
        return self.failed == 0 and self.stopped is None


def run_text(text: str) -> ProgramResult:
    """Run each command of a program, as planchez's ``run-program`` does."""
    defs: dict[str, object] = {}
    lines: list[str] = []
    failures: list[str] = []
    ok = bad = 0
    try:
        items = read_items(text)
    except PlanTooDeep:
        return ProgramResult(0, 0, lines, failures, stopped="toodeep")
    for item, src in items:
        us = _units(item)
        try:
            if (len(us) >= 3 and us[0][0] == "word" and _lower(us[0][1])
                    and us[1] == ("rune", "=")):
                defs[us[0][1]] = core._guard(_value_of_units, defs, us[2:])
                continue
            if not (len(us) >= 2 and us[0][0] == "word" and _upper(us[0][1])
                    and us[1][0] == "nest" and us[1][1] == "["):
                raise BadSyntax("not a command")
            rule = us[0][1]
            args = core._guard(lambda: [_value(defs, i) for i in us[1][2]])
            rest = us[2:]
            if not rest:
                lines.append(src + "\n  = " + _outcome(rule, args)[1]())
                continue
            if rest[0] != ("rune", "==>"):
                raise BadSyntax("expected ==>")
            got, display = _outcome(rule, args)
            want = _expected(defs, rest[1:])
            if got == want:
                lines.append("ok    " + src)
                ok += 1
            else:
                line = "FAIL  " + src + "\n  got " + display()
                lines.append(line)
                failures.append(line)
                bad += 1
        except BadSyntax as e:
            line = "SYNTAX " + src + "\n      " + str(e)
            lines.append(line)
            failures.append(line)
            bad += 1
        except PlanCrash:
            return ProgramResult(ok, bad, lines, failures, crashed=True,
                                 stopped="crash")
        except PlanDiverge:
            return ProgramResult(ok, bad, lines, failures, stopped="diverge")
        except PlanTooDeep:
            return ProgramResult(ok, bad, lines, failures, stopped="toodeep")
    if ok or bad:
        lines.append(f"{ok} passed, {bad} failed")
    return ProgramResult(ok, bad, lines, failures)


def run_program(path: str) -> ProgramResult:
    with open(path, "rb") as f:
        return run_text(f.read().decode("latin-1"))
