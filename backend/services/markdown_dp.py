"""Finite-horizon dynamic programme for marking down one perishable batch.

Shared by the live decision loop (``backend.services.markdown_policy``) and the
offline evaluation (``backend.ml.markdown_policy_sim``), so the policy that was
evaluated is the policy that ships.

Model. The batch is reviewed hourly for ``H`` hours with ``Q`` units on hand.
Demand in hour ``t`` at discount ``d`` is Poisson with rate
``base[t] · (1 - d)^(-ε)``, where ``base[t]`` is the full-price rate for that
hour (it already includes any freshness penalty) and ``ε`` is the constant
price elasticity. Sales are ``min(demand, stock)``; units left at the end cost
``disposal_cost`` each.

Bellman equation, with ``V[H, x] = -disposal_cost · x``::

    V[t, x] = max_d E[ p_d · min(D, x) + V[t + 1, x - min(D, x)] ],  D ~ Poisson(λ_t(d))

For every ``x`` at once the expectation is the Poisson pmf times a lower-
triangular Toeplitz matrix of ``V[t + 1]`` plus a sell-out tail term, so one
hour is a single matrix product (see ``_Kernel`` for the truncation).
"""

from __future__ import annotations

from typing import Sequence

import numpy as np
from scipy.special import gammaln

DISCOUNT_GRID = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.85)
_TIE_TOLERANCE = 1e-9  # prefer the smaller discount when two are worth the same


class _Kernel:
    """Precomputed indices for the expectation step at one stock size.

    Demand above ``λ + 12·sqrt(λ) + 20`` has probability below 1e-20 for every
    rate used, so the pmf is truncated there; the sell-out tail ``P(D >= x)``
    still accounts for all of it. That keeps an hour at ``O(D · K · Q)`` with
    ``K`` ≈ demand per hour, instead of ``O(D · Q²)``.
    """

    def __init__(self, quantity: int, max_rate: float):
        self.quantity = quantity
        self.cutoff = int(min(quantity, np.ceil(max_rate + 12.0 * np.sqrt(max_rate) + 20.0)))
        self.k = np.arange(self.cutoff + 1)
        k, x = np.ogrid[: self.cutoff + 1, : quantity + 1]
        self.sold_before = k < x                         # demand k leaves x - k units when k < x
        self.left = np.clip(x - k, 0, quantity)

    def tables(self, rates: np.ndarray):
        rates = np.maximum(np.asarray(rates, dtype=float), 1e-12)[:, None]
        pmf = np.exp(self.k * np.log(rates) - rates - gammaln(self.k + 1))
        width = self.quantity + 1
        below = np.zeros((pmf.shape[0], width))
        below[:, 1: self.cutoff + 2] = np.cumsum(pmf, axis=1)[:, : width - 1]
        below[:, self.cutoff + 2:] = 1.0
        at_least = np.clip(1.0 - below, 0.0, 1.0)            # P(D >= x)
        partial = np.zeros((pmf.shape[0], width))             # E[D; D < x]
        partial[:, 1: self.cutoff + 2] = np.cumsum(pmf * self.k, axis=1)[:, : width - 1]
        if self.cutoff + 2 < width:
            partial[:, self.cutoff + 2:] = partial[:, [self.cutoff + 1]]
        return pmf, at_least, partial + at_least * np.arange(width)

    def future(self, next_value: np.ndarray, pmf: np.ndarray, at_least: np.ndarray) -> np.ndarray:
        """Row i: E[next_value[x - min(D_i, x)]] for every stock level x."""
        shifted = np.where(self.sold_before, next_value[self.left], 0.0)   # (K + 1, Q + 1)
        return pmf @ shifted + at_least * next_value[0]

    def expect(self, next_value: np.ndarray, rates: np.ndarray, unit_prices: np.ndarray) -> np.ndarray:
        """Row i: E[p_i · min(D_i, x) + next_value[x - min(D_i, x)]] for every stock level x."""
        pmf, at_least, expected_sales = self.tables(rates)
        return unit_prices[:, None] * expected_sales + self.future(next_value, pmf, at_least)


def expected_step(next_value: np.ndarray, rate: float, unit_price: float) -> np.ndarray:
    """``E[unit_price · min(D, x) + next_value[x - min(D, x)]]`` for every stock level ``x``."""
    kernel = _Kernel(len(next_value) - 1, rate)
    return kernel.expect(np.asarray(next_value, dtype=float), np.array([rate]), np.array([unit_price]))[0]


def _rate(base_rate: float, discount: float, elasticity: float) -> float:
    return float(base_rate) * (1.0 - float(discount)) ** (-float(elasticity))


def solve(
    hourly_base_rate: Sequence[float],
    *,
    elasticity: float,
    base_price: float,
    quantity: int,
    disposal_cost: float,
    grid: Sequence[float] = DISCOUNT_GRID,
):
    """Optimal discount for every (hour, stock) pair and the expected value-to-go.

    Returns ``(discounts, value)`` with shapes ``(H, Q + 1)`` and ``(H + 1, Q + 1)``.
    ``value[0, Q]`` is expected revenue minus disposal cost from now on.
    """
    base = np.asarray(hourly_base_rate, dtype=float)
    horizon = len(base)
    grid = np.asarray(grid, dtype=float)
    prices = base_price * (1.0 - grid)
    multipliers = (1.0 - grid) ** (-float(elasticity))
    value = np.empty((horizon + 1, quantity + 1))
    value[horizon] = -disposal_cost * np.arange(quantity + 1)
    choice = np.zeros((horizon, quantity + 1), dtype=int)
    kernel = _Kernel(quantity, float(base.max(initial=0.0) * multipliers.max()))
    for t in range(horizon - 1, -1, -1):
        candidates = kernel.expect(value[t + 1], base[t] * multipliers, prices)
        best = candidates.max(axis=0)
        choice[t] = np.argmax(candidates >= best - _TIE_TOLERANCE, axis=0)
        value[t] = best
    return grid[choice], value


def evaluate(
    hourly_base_rate: Sequence[float],
    discounts: np.ndarray,
    *,
    elasticity: float,
    base_price: float,
    quantity: int,
    disposal_cost: float,
) -> dict:
    """Expected revenue, disposal cost and leftover stock of a given policy.

    ``discounts`` has shape ``(H, Q + 1)``: the discount the policy would set in
    hour ``t`` with ``x`` units on hand. Uses the same model as :func:`solve`,
    so ``evaluate(solve(...)[0])`` reproduces the optimal value.
    """
    base = np.asarray(hourly_base_rate, dtype=float)
    horizon = len(base)
    stock = np.arange(quantity + 1)
    revenue = np.zeros(quantity + 1)
    leftover = stock.astype(float)
    discounts = np.asarray(discounts, dtype=float)
    kernel = _Kernel(quantity, _rate(base.max(initial=0.0), float(discounts.max(initial=0.0)), elasticity))
    for t in range(horizon - 1, -1, -1):
        # One row per distinct discount this hour; each stock level then reads its own row.
        levels, row = np.unique(discounts[t], return_inverse=True)
        pmf, at_least, expected_sales = kernel.tables(base[t] * (1.0 - levels) ** (-float(elasticity)))
        all_revenue = (base_price * (1.0 - levels))[:, None] * expected_sales + kernel.future(revenue, pmf, at_least)
        all_leftover = kernel.future(leftover, pmf, at_least)
        revenue, leftover = all_revenue[row, stock], all_leftover[row, stock]
    return {
        "revenue": float(revenue[quantity]),
        "leftover_units": float(leftover[quantity]),
        "disposal_cost": float(disposal_cost * leftover[quantity]),
        "net": float(revenue[quantity] - disposal_cost * leftover[quantity]),
    }
