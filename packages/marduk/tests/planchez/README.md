# planchez test programs

These four files are copied unchanged from planchez's `test/` directory
(the PLAN v1 implementation in Chez Scheme, December 2026 snapshot), where
`planchez` and `planspec` both run them with the same results:

- `rules.plan`: the test program of the PLAN v1 specification.
  `rules.expected` is what `planspec` prints for it.
- `laziness.plan`: call by name, call by need, cycles through lets, and
  sharing during normalisation.
- `jets.plan`: naive laws for `Add`, `Sub`, `Mul`, `Div` and `Equal`,
  with the names and arities that planchez's jet table matches.

`test_v1_planchez.py` runs them on `marduk.v1` through
`marduk.v1.notation`.  When planchez changes, copy them again.
