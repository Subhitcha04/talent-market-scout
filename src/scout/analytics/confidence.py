"""Statistical honesty helpers. Every share/median in the brief carries n and a confidence label computed here."""
from __future__ import annotations

import math

import numpy as np

Z = 1.96


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% Wilson interval for a proportion k/n (well-behaved at small n and near 0/1, unlike the normal approx)."""
    if n == 0:
        return (0.0, 1.0)
    p, z2 = k / n, Z * Z
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = Z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def label_from_n(n: int) -> str:
    """Wilson half-width at p=0.5: n=40 -> ~15 pts, n=100 -> ~10 pts. Below 15 postings we call it Low."""
    return "High" if n >= 100 else "Medium" if n >= 40 else "Low"


def share_confidence(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    width = (hi - lo) / 2
    return "High" if width <= 0.10 else "Medium" if width <= 0.16 else "Low"


def bootstrap_median_ci(values: list[float], iters: int = 2000, seed: int = 7) -> tuple[float, float]:
    rng = np.random.default_rng(seed)                       # seeded: the same data always gives the same brief
    arr = np.asarray(values, dtype=float)
    meds = np.median(rng.choice(arr, size=(iters, len(arr)), replace=True), axis=1)
    return float(np.percentile(meds, 2.5)), float(np.percentile(meds, 97.5))