"""Coevolution's genome-to-global-mask bridge.

A cooperative-coevolution tribe owns one class, and its genome switches that class's units of rows
(tribes_ga.units). To be scored, a tribe genome must be *stitched* into a full-pool mask alongside the other
tribes' current champions. This is the only place that mapping lives.
"""
from __future__ import annotations

from typing import List

import numpy as np

from tribes_ga.genome import Individual
from tribes_ga.units import ClassLayout


def stitch(members: List[Individual], layouts: List[ClassLayout], pool_size: int) -> np.ndarray:
    """Combine one champion per class into a single global-pool mask."""
    full = np.zeros(pool_size, dtype=np.int8)
    for layout, ind in zip(layouts, members):
        full[layout.rows(ind.express())] = 1
    return full


def stitch_with(candidate: Individual, c: int, bests: List[Individual],
                layouts: List[ClassLayout], pool_size: int) -> np.ndarray:
    """Global mask using `candidate` for class `c` and the current best for every
    other class — the cooperative evaluation context for one tribe's individual."""
    full = np.zeros(pool_size, dtype=np.int8)
    for t, layout in enumerate(layouts):
        full[layout.rows((candidate if t == c else bests[t]).express())] = 1
    return full
