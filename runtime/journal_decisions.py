"""Numerical helpers for editable decision charts, independent of Origin."""
from collections.abc import Mapping, Sequence
from math import isfinite


def _finite(values):
    items = tuple(map(float, values))
    if not items or not all(map(isfinite, items)):
        raise ValueError("Use nonempty finite series; handle infeasible options explicitly")
    return items


def winner_segments(x: Sequence[float], scores: Mapping[str, Sequence[float]], *, maximize=True):
    """Return (left, right, winners) on the piecewise-linear envelope.

    All series must be feasible on the full interval. Test *every* pair inside
    each grid cell because a third curve can win between two sampled nodes.
    Ties over an interval retain every name. Isolated ties are endpoints.
    """
    xs = _finite(x)
    table = {k: _finite(v) for k, v in scores.items()}
    if len(xs) < 2 or any(u >= v for u, v in zip(xs, xs[1:])):
        raise ValueError("Use strictly increasing grid coordinates")
    if not table or any(len(v) != len(xs) for v in table.values()):
        raise ValueError("Supply one score per option at every grid point")
    result = []
    for i, (left, right) in enumerate(zip(xs, xs[1:])):
        lines = [(v[i], v[i+1]) for v in table.values()]
        cuts = {0., 1.}
        for j, (u, v) in enumerate(lines):
            for p, q in lines[:j]:
                a, b = u - p, v - q
                if a < 0 < b or b < 0 < a:
                    cuts.add(a / (a-b))
        cuts = sorted(cuts)
        for lo, hi in zip(cuts, cuts[1:]):
            mid = (lo + hi) / 2
            values = [(1-mid)*u + mid*v for u, v in lines]
            best = (max if maximize else min)(values)
            winners = tuple(k for k, v in zip(table, values) if v == best)
            a = left if lo == 0 else left + lo*(right-left)
            b = right if hi == 1 else left + hi*(right-left)
            if a >= b:
                continue
            if result and result[-1][2] == winners:
                a = result.pop()[0]
            result.append((a, b, winners))
    return result


def pareto_mask(x, y, *, maximize_x=True, maximize_y=True):
    """True for non-dominated pairs in input order. Retain equal efficient points."""
    xs, ys = _finite(x), _finite(y)
    if len(xs) != len(ys):
        raise ValueError("Both objectives must have a value for every option")
    oriented = [(u if maximize_x else -u, v if maximize_y else -v, i)
                for i, (u, v) in enumerate(zip(xs, ys))]
    keep = [False] * len(xs)
    best, last = -float("inf"), None
    for a, b, i in sorted(oriented, reverse=True):
        if b > best or last == (a, b):
            keep[i] = True
            best, last = b, (a, b)
    return keep
