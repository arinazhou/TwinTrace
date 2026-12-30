"""Indexed temporal join and one-to-one assignment.

Both steps are array operations. Candidate generation is a binary search per source event,
O(n log m + E) for E candidate pairs, instead of the O(n * m) all-pairs comparison.
"""

from __future__ import annotations

import numpy as np


def candidate_pairs(
    source_t: np.ndarray, reference_t: np.ndarray, tolerance_s: float
) -> tuple[np.ndarray, np.ndarray]:
    """All (i, j) with |source_t[i] - reference_t[j]| <= tolerance. `reference_t` is sorted."""
    lo = np.searchsorted(reference_t, source_t - tolerance_s, side="left")
    hi = np.searchsorted(reference_t, source_t + tolerance_s, side="right")
    counts = hi - lo
    i = np.repeat(np.arange(len(source_t)), counts)
    # Within each source's block, count 0,1,2,... and shift by that block's lower bound.
    block_start = np.repeat(np.cumsum(counts) - counts, counts)
    j = np.arange(len(i)) - block_start + np.repeat(lo, counts)
    return i, j


def _best_and_gap(group: np.ndarray, cost: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per pair: is it its group's cheapest, and how far behind is the group's runner-up?"""
    order = np.lexsort((cost, group))  # stable, so equal costs keep input order
    g, c = group[order], cost[order]
    first = np.r_[True, g[1:] != g[:-1]]
    gap = np.full(len(g), np.inf)
    has_next = np.r_[g[1:] == g[:-1], False]
    gap[has_next] = c[np.flatnonzero(has_next) + 1] - c[has_next]
    best_out = np.empty(len(g), dtype=bool)
    gap_out = np.empty(len(g))
    best_out[order] = first
    gap_out[order] = gap
    return best_out, gap_out


def assign(
    i: np.ndarray, j: np.ndarray, cost: np.ndarray, margin: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One-to-one assignment by repeated mutual-best selection.

    Each round accepts pairs that are the cheapest option for *both* sides and beat both
    runners-up by at least `margin`, then removes the used events. Removing them can settle
    pairs that were contested before, so rounds repeat until nothing changes. Whatever still
    has candidates at that point is ambiguous: accepting it would be a coin toss.

    With margin = 0 this equals greedy assignment in ascending cost order.
    Returns (accepted pair indices, runner-up gap for each, still-contested source indices).
    """
    alive = np.arange(len(i))
    # Global (cost, i, j) order makes ties deterministic and consistent on both sides.
    alive = alive[np.lexsort((j, i, cost))]
    accepted, gaps = [], []
    while len(alive):
        ai, aj, ac = i[alive], j[alive], cost[alive]
        best_i, gap_i = _best_and_gap(ai, ac)
        best_j, gap_j = _best_and_gap(aj, ac)
        gap = np.minimum(gap_i, gap_j)
        take = best_i & best_j & (gap >= margin)
        if not take.any():
            break
        accepted.append(alive[take])
        gaps.append(gap[take])
        alive = alive[~(np.isin(ai, ai[take]) | np.isin(aj, aj[take]))]
    if not accepted:
        return np.empty(0, dtype=int), np.empty(0), np.unique(i[alive])
    return np.concatenate(accepted), np.concatenate(gaps), np.unique(i[alive])
