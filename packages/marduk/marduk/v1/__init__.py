"""PLAN v1: the evaluator for the first frozen version of the PLAN
specification.  See :mod:`marduk.v1.core`.

This package is independent of :mod:`marduk.runtime`, which implements
the older Reaver semantics.  Import it explicitly::

    from marduk import v1
"""

from .core import *  # noqa: F401,F403
from .core import __all__  # noqa: F401
