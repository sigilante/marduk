# Marduk

Python implementation of the PLAN Combinator Calculus with a Jupyter kernel for interactive evaluation.  Emulates the [Reaver](https://github.com/sol-plunder/reaver) system.

**Status:  Marduk successfully implements PLAN and the `plan` Jupyter kernel works.  While there may be bugfixes or minor QOL updates, the project nears completion.**

![](https://upload.wikimedia.org/wikipedia/commons/c/c3/Chaos_Monster_and_Sun_God.png)

This project consists of two packages:

1. `marduk`: Core library implementing PLAN evaluation.
2. `plan-kernel`: Jupyter kernel for interactive PLAN/BPLAN evaluation.

## Marduk - Core Library

Library supplying a Python implementation of the PLAN Combinator Calculus.

### Installation

```bash
git clone https://github.com/sigilante/marduk.git
pip install ./packages/plan
# or from GitHub:
pip install git+https://github.com/sigilante/marduk.git#subdirectory=packages/marduk
```

### Usage

```python
from marduk import plan, parse_noun

# Parse and evaluate Nock expressions
result = plan(42, parse_noun("[0 1]"))
print(result)  # 42

# Increment
result = plan(41, parse_noun("[4 0 1]"))
print(result)  # 42
```

See the [README](packages/marduk/README.md) for further details.

### PLAN v1

`marduk.v1` implements the first version of the PLAN specification (five
primops, a by-name `eval`, flat let tables), separately from the
Reaver-era runtime above; nothing in it imports from `marduk.runtime`.

```python
from marduk.v1 import apply, pin, notation, seed, jets
from marduk.v1.intrinsics import INTRINSICS

apply(INTRINSICS["Add"], [2, 3])       # 5, by an ordinary PLAN law
jets.install_planchez_jets()           # native Add, Sub, Mul, Div, Equal, SeedHash
apply(INTRINSICS["Add"], [2, 3])       # 5, by the jet

seed.pin_hash(pin(5))                  # a pin's identity: the SHA-256 of its seed

notation.run_text('id={1 "id" 1}\nE[(id 7)]==>7').ok   # True
```

- `marduk.v1.core`: the evaluator (`eval_`, `apply`, `norm`, `law`, `pin`).
  Results are values or one of `PlanCrash`, `PlanDiverge`, and
  `PlanTooDeep` (a limit of this implementation, not of the program).
- `marduk.v1.seed`: seeds and pin hashes, per `seed.md`.
- `marduk.v1.notation`: the `.plan` test notation planchez reads; Ben's
  test programs are in `packages/marduk/tests/planchez/`.
- `marduk.v1.jets`: native code, matched by a pinned law's name and arity.
  This keying is provisional: once the jet laws are frozen it will be the
  pin's hash.  Until then a program's own law that happens to be called,
  say, `Add` with two arguments gets the jet instead, which is not what
  the spec says; install jets only for programs that use these names as
  planchez does.  The registry starts empty, and the registry, its on/off
  switch and the evaluation strategy (`set_memoize`) are process-wide.

## PLAN Kernel

A Jupyter kernel for interactive PLAN evaluation.

### Installation

```bash
# Install the core library first
pip install marduk

# Then install the kernel
pip install plan-kernel
plan-kernel-install
```

### Usage

Start Jupyter:

```bash
jupyter notebook
```

Create a new notebook and select "PLAN" as the kernel.

```
:subject [1 2 3 4 5]
```

```
:formula [4 4 4 4 0 6]
```

See the [README](packages/plan_kernel/README.md) for further details and the [TUTORIAL](packages/plan_kernel/TUTORIAL.ipynb) for more examples of use.

## Examples

* TODO

## License

This project is licensed under the MIT License - see [LICENSE](./LICENSE) for details.

## Versions
