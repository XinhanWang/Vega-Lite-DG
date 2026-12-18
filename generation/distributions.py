"""Shared sample distributions. All randomness belongs to the current sample."""

import numpy as np


def observations(rng, family, n):
    if family in ("bimodal", "multimodal"):
        centers = [-1.3, 1.3] if family == "bimodal" else [-2.5, 0, 2.5]
        return rng.normal(rng.choice(centers, n), rng.uniform(0.3, 0.65), n)
    return {
        "normal": lambda: rng.normal(size=n),
        "uniform": lambda: rng.uniform(-2, 2, n),
        "lognormal": lambda: rng.lognormal(0, 0.62, n),
        "exponential": lambda: rng.exponential(1.2, n),
        "skewed": lambda: rng.gamma(2, 0.85, n),
        "heavy_tail": lambda: rng.standard_t(4, n),
    }[family]()


def edges(rng, low, high, count, mode):
    widths = rng.uniform(0.55, 1.55, count) if mode == "unequal" else np.ones(count)
    return np.round(low + (high - low) * np.r_[0, widths.cumsum()] / widths.sum(), 2)
