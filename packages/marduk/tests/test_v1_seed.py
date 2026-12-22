"""Seeds, against the examples of seed.md and the round trip."""

import hashlib

import pytest

from marduk.v1 import core, notation
from marduk.v1.core import Node, PlanCrash, deref, law, pin, data
from marduk.v1.seed import seed, pin_hash, unseed, subpins, table_hashes


def contents(x) -> bytes:
    """The seed of #x without its table byte, when x has no subpins."""
    s = seed(pin(x))
    assert s[0] == 0x81
    return s[1:]


def text(s: str) -> int:
    return int.from_bytes(s.encode(), "little")


# seed.md section 5, the table of values
@pytest.mark.parametrize("make, want", [
    (lambda: 5, "85"),
    (lambda: text("hi"), "216869"),
    (lambda: data(0, 1, 2), "518182"),
    (lambda: law(1, text("f"), 1), "11e681"),
    (lambda: core._clo(law(3, 0, 1), (1, 2)), "50138081 8182"),
    (lambda: data(0, *[1] * 8), "4188" + "81" * 8),
    (lambda: law(20, 0, 0), "10948080"),
    (lambda: law(data(0, 1), 0, 0), "1049818080"),
])
def test_value_examples(make, want):
    assert contents(make()).hex() == want.replace(" ", "")


def test_large_natural_example():
    n = 2 ** 256
    assert contents(n) == bytes([0x08, 0x21]) + n.to_bytes(33, "little")


def test_whole_seed_examples():
    five = pin(5)
    f = pin(law(1, text("f"), 1))
    assert seed(five).hex() == "8185"
    assert pin_hash(five).hex() == (
        "d1b6c534006713b81a3351dbcb9a1276812124ae0663432f3c2b68bb4df61dea")
    assert seed(f).hex() == "8111e681"
    assert pin_hash(f).hex() == (
        "f1d9860f2f89b9d2ff5c6cef04be9332e7ccdebf42e1cb7e18bfa0098fff40a9")
    both = pin(data(0, five, f))
    s = seed(both)
    assert len(s) == 70
    assert s[:2] == bytes([0x08, 0x41])
    assert s[2:66] == pin_hash(five) + pin_hash(f)
    assert s[66:] == bytes([0x01, 0x51, 0x01, 0x02])
    assert pin_hash(both).hex() == (
        "74ab9bd32f1aeb714dcbe13e33a09b73c2919f73cbb8ecc96237802291f56cbd")
    assert table_hashes(s) == [pin_hash(five), pin_hash(f)]


def test_subpins_are_once_each_by_hash_in_walk_order():
    a, a2, b = pin(1), pin(1), pin(2)        # a and a2 are equal pins
    p = pin(data(0, b, a, a2, b))
    assert [pin_hash(s) for s in subpins(p)] == [pin_hash(b), pin_hash(a)]
    assert seed(p)[-5:] == bytes([0x61, 0x01, 0x02, 0x02, 0x01])


def test_hash_ignores_sharing_and_thunks():
    inc = core.primop(3)
    t = Node(core.THK, inc, 1)                 # (inc 1), not yet evaluated
    p = pin(data(0, t, t))                     # one thunk, shared by two items
    assert deref(p.x).y[0].k == core.THK       # pinning left the items alone
    assert pin_hash(p) == pin_hash(pin(data(0, 2, 2)))


def roundtrip(p):
    s = seed(p)
    q = unseed(subpins(p), s)
    assert seed(q) == s and pin_hash(q) == pin_hash(p)
    return q


@pytest.mark.parametrize("x", [
    0, 127, 128, 255, 256, 2 ** 256 - 1, 2 ** 256, 2 ** 3000,
    lambda: data(0, *range(20)),
    lambda: data(7, 1),
    lambda: data(200, 1, 2),
    lambda: law(2, text("k"), 1),
    lambda: core._clo(law(3, 0, 1), (1, 2)),
    lambda: law(0, 0, data(0, 1)),
    lambda: data(0, *[pin(i) for i in range(10)]),
    lambda: pin(pin(3)),
])
def test_roundtrip(x):
    roundtrip(pin(x() if callable(x) else x))


@pytest.mark.parametrize("hexs, why", [
    ("", "empty"),
    ("81", "a table and no contents"),
    ("4081", "no table"),
    ("8285", "table whose top byte is not 1"),
    ("818500", "a byte after the contents"),
    ("812005", "a mid-sized natural below 128"),
    ("81210500", "padding: the highest byte is 0"),
    ("81080120" + "ff" * 32, "a large natural of only 32 bytes"),
    ("81090100" + "21" + "ff" * 33, "padding in a large natural's length"),
    ("81418181", "a count of 1 written after sss = 0"),
    ("81488181", "the head 1 written after ttt = 0"),
    ("8148" "4981" "81", "a closure as a closure's head"),
    ("8110818080", "the arity 1 written after aaaa = 0"),
    ("8148118080" "85", "{1 0 0}[5]: as many items as the arity"),
    ("8101", "a reference to a subpin beyond the table"),
])
def test_rejects(hexs, why):
    with pytest.raises(PlanCrash):
        unseed([], bytes.fromhex(hexs))


def test_rejects_bad_subpin_references():
    five = pin(5)
    s = seed(pin(data(0, five)))
    with pytest.raises(PlanCrash):
        unseed([], s)                       # table names a pin not given
    with pytest.raises(PlanCrash):
        unseed([pin(6)], s)                 # wrong pin
    unseed([five], s)


def test_notation_rules():
    n = int.from_bytes(bytes.fromhex("81518182"), "little")     # #[1 2]
    r = notation.run_text(f"""
        x=(#[1 2])
        SEED[x]==>{n}
        UNSEED[{n}]==>(#[1 2])
        PINHASH[x]==>{int.from_bytes(hashlib.sha256(bytes.fromhex("81518182")).digest(), "little")}
        SEED[5]==>CRASH[]
    """)
    assert r.failures == [] and r.passed == 4


def test_huge_declared_count_crashes_without_allocating():
    # A closure that claims about 4e11 items in 8 bytes.  The decoder must
    # run out of input, not try to make room for the items first.
    with pytest.raises(PlanCrash):
        unseed([], bytes.fromhex("8142246262787961"))


def test_notation_prints_naturals_beyond_python_digit_limit():
    digits = "1" + "0" * 5000                 # 10**5000
    r = notation.run_text(f"E[{digits}]==>{digits}\nE[{digits}]")
    assert r.failures == [] and r.lines[1] == f"E[{digits}]\n  = {digits}"


def test_seed_hash_jet():
    from marduk.v1 import jets
    jets.install_planchez_jets()
    sh = pin(law(1, text("SeedHash"), 0))       # any body: the jet decides
    p = pin(5)
    assert core.apply(sh, [p]) == int.from_bytes(pin_hash(p) + b"\x01", "little")
    assert core.apply(sh, [5]) == 0


# Review findings (December 2026).

def test_subpin_references_must_be_canonical():
    # Each seed below is well formed but for one rule, and is given every
    # subpin it lists, so only that rule can reject it.
    a, b = pin(5), pin(6)
    ha, hb = pin_hash(a), pin_hash(b)
    assert unseed([a], _table(ha) + bytes([0x01])) is not None     # <0>
    with pytest.raises(PlanCrash, match="not canonical"):
        unseed([a], _table(ha) + bytes([0x00, 0x80]))  # index 0 written long
    with pytest.raises(PlanCrash, match="unused"):
        unseed([a, b], _table(ha, hb) + bytes([0x01]))          # b unused
    good = bytes([0x59, 0x01, 0x02, 0x01])                       # [<0> <1> <0>]
    assert unseed([a, b], _table(ha, hb) + good) is not None
    with pytest.raises(PlanCrash, match="out of order"):
        unseed([a, b], _table(ha, hb) + bytes([0x59, 0x02, 0x01, 0x02]))


def _table(*hashes) -> bytes:
    from marduk.v1.seed import _put_nat
    out = bytearray()
    _put_nat(out, int.from_bytes(b"".join(hashes) + b"\x01", "little"))
    return bytes(out)


def test_a_subpin_listed_twice_is_rejected():
    five = pin(5)
    h = pin_hash(five)
    bs = _table(h, h) + bytes([0x51, 0x01, 0x02])   # [<0> <1>]: both are five
    with pytest.raises(PlanCrash, match="twice"):
        unseed([five, five], bs)
    with pytest.raises(PlanCrash, match="twice"):
        table_hashes(bs)


@pytest.mark.parametrize("hexs", ["080163", "08010101", "0821" + "00" * 33])
def test_table_hashes_rejects_non_canonical_tables(hexs):
    with pytest.raises(PlanCrash):
        table_hashes(bytes.fromhex(hexs))


def test_deep_values_round_trip():
    v = 0
    for _ in range(60_000):                 # deeper than Python's stack
        v = core._clo(0, [v, 1])
    p = Node(core.PIN, v)
    bs = seed(p)
    assert seed(unseed([], bs)) == bs


def test_deeply_nested_pins_hash():
    p = pin(0)
    for _ in range(60_000):
        p = Node(core.PIN, core._clo(0, [p]))
    assert len(pin_hash(p)) == 32


@pytest.mark.parametrize("prog", [
    'f={1 "f" 1}\na=(#(f[5]))\nSEED[a]',      # as many items as the arity
    'b=(#([1][2]))\nSEED[b]',                  # a closure headed by a closure
])
def test_encoder_crashes_on_a_pending_call(prog):
    assert notation.run_text(prog).lines[-1].endswith("= CRASH[]")


def test_seed_size_is_capped(monkeypatch):
    from marduk.v1 import seed as sd
    monkeypatch.setattr(sd, "MAX_SEED_BYTES", 1 << 16)
    v = 1
    for _ in range(64):                     # shares: the seed is 2**64 long
        v = core._clo(0, [v, v])
    with pytest.raises(core.PlanTooDeep):
        seed(Node(core.PIN, v))
