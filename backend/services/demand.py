"""Full-price demand rate for one product at one store, from its sales history.

The naive estimate, units sold divided by hours elapsed, is biased low for
exactly the products a markdown matters most for: ones that sell out. Three
corrections, each evaluated in ``docs/evaluation/demand_estimate.md``:

1. **Censoring.** Sales are observed per interval (an hour, or the time
   between two WMS syncs). Hours with nothing on the shelf carry no exposure.
   An interval that ended sold out says only that demand was *at least* the
   units sold, so it enters the likelihood as ``P(D >= sold)``, not
   ``P(D = sold)``.
2. **Time of day.** Exposure is weighted by an hour-of-day profile, so an
   evening interval and a 3 a.m. interval are not treated as equal, and the
   pricing plan sees when in the day its remaining hours fall.
3. **Pooling.** The rate has a Gamma prior centred on the same product's rate
   at the organization's other stores, worth ``prior_strength`` hours of
   exposure. A product with a few days of history borrows strength instead of
   falling back to the freshness rule.

Model: units sold in interval ``i`` are Poisson with mean ``r · w_i``, where
``r`` is the rate per average hour and ``w_i`` the profile-weighted in-stock
hours of the interval. ``fit_rates`` maximises the posterior over ``log r``;
the score is monotone in ``log r``, so a vectorised bisection finds the root
for many series at once. With no censored intervals the answer is the closed
form ``(S + κ·r_prior) / (E + κ)``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from scipy.special import gammainc, gammaln

# Demand by local hour of day, mean 1. Estimated on FreshRetailNet-50K from
# fully in-stock hours only (stockouts cluster late in the day and would
# flatten the evening). A prior from another market, not a measurement of
# these stores; ``backend.ml.demand_eval`` re-estimates it per fold.
HOUR_PROFILE = np.array([
    0.211, 0.120, 0.071, 0.051, 0.063, 0.225, 0.656, 1.274, 1.966, 2.291, 2.175, 1.619,
    1.260, 1.191, 1.420, 1.887, 2.104, 1.649, 1.142, 0.908, 0.781, 0.474, 0.294, 0.168,
])
HOUR_PROFILE = HOUR_PROFILE / HOUR_PROFILE.mean()

# Stores are in India; ledger times are naive UTC.
LOCAL_UTC_OFFSET = timedelta(hours=5, minutes=30)

# Prior worth this many profile-weighted hours of the product's own exposure.
# Chosen on the first two backtest origins only (see demand_eval).
PRIOR_STRENGTH_HOURS = 24.0

MIN_SALE_INTERVALS = 3
MIN_HISTORY_HOURS = 24.0

_LOG_RATE_BOUNDS = (np.log(1e-6), np.log(1e4))


# ── Core estimator (shared by the API and the offline evaluation) ───────────


def fit_rates(units, weights, censored, prior_rate=None, prior_strength: float = 0.0,
              iterations: int = 60) -> np.ndarray:
    """Posterior-mode rate per series.

    ``units``, ``weights`` and ``censored`` have shape ``(n_series, n_intervals)``
    (pad with ``weight = 0``). ``prior_rate`` is ``None`` or shape ``(n_series,)``;
    NaN entries mean "no prior" for that series. Returns NaN where a series has
    neither exposure nor a prior.
    """
    s = np.atleast_2d(np.asarray(units, dtype=float))
    w = np.atleast_2d(np.asarray(weights, dtype=float))
    flagged = np.atleast_2d(np.asarray(censored, dtype=bool))
    c = flagged & (w > 0) & (s > 0)   # a sell-out with no sales says nothing: P(D >= 0) = 1
    open_ = (w > 0) & ~flagged        # fully observed intervals
    n = s.shape[0]
    if prior_rate is None or prior_strength <= 0:
        a = np.zeros(n)
        b = np.zeros(n)
    else:
        prior = np.asarray(prior_rate, dtype=float).reshape(n)
        has = np.isfinite(prior) & (prior > 0)
        a = np.where(has, prior_strength * np.where(has, prior, 0.0), 0.0)
        b = np.where(has, prior_strength, 0.0)

    s_open = np.where(open_, s, 0.0).sum(axis=1)
    e_open = np.where(open_, w, 0.0).sum(axis=1)
    rates = np.full(n, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        closed = (s_open + a) / (e_open + b)
    no_censoring = ~c.any(axis=1)
    rates[no_censoring] = closed[no_censoring]

    rows = np.flatnonzero(~no_censoring)
    if rows.size:
        rates[rows] = _bisect(s[rows], w[rows], c[rows], s_open[rows], e_open[rows], a[rows], b[rows], iterations)
    has_info = (e_open + b > 0) | c.any(axis=1)
    rates[~has_info] = np.nan
    return rates


def _bisect(s, w, c, s_open, e_open, a, b, iterations):
    """Root of the score in ``log r`` for series with censored intervals."""
    rows, cols = np.nonzero(c)  # censored entries are sparse; work on them only
    shape, weight = s[rows, cols], w[rows, cols]
    log_gamma_shape = gammaln(shape)
    n = s.shape[0]

    def score(log_rate):
        r = np.exp(log_rate)
        lam = np.maximum(r[rows] * weight, 1e-300)
        # d/dlog r of log P(D >= s) = λ f(λ) / P(s, λ), f the Gamma(s) density.
        log_p = np.log(np.maximum(gammainc(shape, lam), 1e-300))
        hazard = np.exp(shape * np.log(lam) - lam - log_gamma_shape - log_p)
        censored_part = np.bincount(rows, weights=hazard, minlength=n)
        return s_open - r * e_open + censored_part + a - b * r

    low = np.full(s.shape[0], _LOG_RATE_BOUNDS[0])
    high = np.full(s.shape[0], _LOG_RATE_BOUNDS[1])
    for _ in range(iterations):
        mid = 0.5 * (low + high)
        positive = score(mid) > 0
        low = np.where(positive, mid, low)
        high = np.where(positive, high, mid)
    return np.exp(0.5 * (low + high))


# ── Hour-of-day weighting ────────────────────────────────────────────────────


def profile_weight(start_local: datetime, end_local: datetime, profile=HOUR_PROFILE) -> float:
    """Profile-weighted hours between two local times (partial hours pro rata)."""
    if end_local <= start_local:
        return 0.0
    total = 0.0
    cursor = start_local
    while cursor < end_local:
        next_hour = cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        step_end = min(next_hour, end_local)
        total += profile[cursor.hour] * (step_end - cursor).total_seconds() / 3600
        cursor = step_end
    return total


def upcoming_profile(now_utc: datetime, hours: int, profile=HOUR_PROFILE) -> np.ndarray:
    """Profile multipliers for each of the next ``hours`` hours, in store-local time."""
    first = (now_utc + LOCAL_UTC_OFFSET).hour
    return profile[(first + np.arange(hours)) % 24]


# ── Intervals from the stock ledger ──────────────────────────────────────────


SALE = "sale"                    # full-price sale: closes an interval and counts
DISCOUNTED_SALE = "discounted"   # sale during a markdown: closes an interval, which is dropped
OTHER = "other"                  # receipt, write-off, count correction: changes stock only


@dataclass(frozen=True)
class Movement:
    at: datetime          # naive UTC
    delta: int
    kind: str = OTHER


@dataclass(frozen=True)
class Intervals:
    units: np.ndarray
    weights: np.ndarray
    censored: np.ndarray
    in_stock_hours: float
    history_hours: float
    ledger_consistent: bool

    @property
    def sale_intervals(self) -> int:
        return int((self.units > 0).sum())

    @property
    def censored_intervals(self) -> int:
        return int((self.censored & (self.units > 0)).sum())


def ledger_intervals(movements: list[Movement], opening_level: int, window_start: datetime,
                     now: datetime, profile=HOUR_PROFILE) -> Intervals:
    """Sale intervals for one product at one store.

    Walks the ledger in time order keeping the on-hand level. Each sale row
    closes an interval that began at the previous sale (or the window start);
    the interval's exposure counts only the time with stock on the shelf, and
    it is censored when the sale left nothing on hand. An interval closed by a
    discounted sale is dropped (it does not measure full-price demand). Time
    after the last sale row is dropped: its sales have not been reported yet.

    If the running level goes negative the ledger is missing receipts, so
    stock-outs cannot be trusted: every interval is then treated as in stock
    and uncensored.
    """
    rows = sorted((m for m in movements if window_start <= m.at <= now), key=lambda m: m.at)
    consistent = opening_level >= 0
    level = opening_level
    for m in rows:
        level += m.delta
        if level < 0:
            consistent = False
            break

    units, weights, censored = [], [], []
    level = opening_level
    cursor = window_start
    exposure = 0.0
    in_stock_hours = 0.0
    for m in rows:
        if level > 0 or not consistent:
            exposure += profile_weight(cursor + LOCAL_UTC_OFFSET, m.at + LOCAL_UTC_OFFSET, profile)
            in_stock_hours += (m.at - cursor).total_seconds() / 3600
        cursor = m.at
        level += m.delta
        if m.kind == SALE and exposure > 0:
            units.append(-m.delta)
            weights.append(exposure)
            censored.append(consistent and level <= 0)
        if m.kind in (SALE, DISCOUNTED_SALE):
            exposure = 0.0
    history = (now - window_start).total_seconds() / 3600
    return Intervals(
        units=np.asarray(units, dtype=float), weights=np.asarray(weights, dtype=float),
        censored=np.asarray(censored, dtype=bool), in_stock_hours=in_stock_hours,
        history_hours=history, ledger_consistent=consistent,
    )


# ── What the pricing policy consumes ─────────────────────────────────────────


@dataclass(frozen=True)
class DemandEstimate:
    """Full-price units per average hour for one product at one store, with its evidence."""

    units_per_hour: float | None
    source: str = "none"
    depletion_events: int = 0          # intervals with at least one sale
    history_hours: float = 0.0
    censored_intervals: int = 0
    in_stock_hours: float = 0.0
    pooled_stores: int = 0             # other stores the prior came from
    prior_units_per_hour: float | None = None
    ledger_consistent: bool = True

    @property
    def own_evidence(self) -> bool:
        return self.depletion_events >= MIN_SALE_INTERVALS and self.history_hours >= MIN_HISTORY_HOURS

    @property
    def usable(self) -> bool:
        has_rate = self.units_per_hour is not None and self.units_per_hour > 0
        return has_rate and (self.own_evidence or self.pooled_stores > 0)

    def why_not_usable(self) -> str | None:
        if self.usable:
            return None
        if not self.depletion_events and not self.pooled_stores:
            return "No recorded sales for this product at this or any other store"
        return (
            f"Too little sales history ({self.depletion_events} sale intervals over "
            f"{self.history_hours:.0f} h; need {MIN_SALE_INTERVALS} over {MIN_HISTORY_HOURS:.0f} h) "
            "and no other store sells it"
        )


def pooled_rate(units, weights, censored) -> float | None:
    """Prior rate from other stores: uncensored units per weighted in-stock hour.

    Deliberately simple (closed form, no censoring correction) so the
    backtest can compute it leave-one-store-out for every series at once; it
    only sets the centre of a prior worth ``PRIOR_STRENGTH_HOURS``.
    """
    keep = (np.asarray(weights) > 0) & ~np.asarray(censored, dtype=bool)
    exposure = float(np.asarray(weights)[keep].sum())
    return float(np.asarray(units)[keep].sum()) / exposure if exposure > 0 else None


def estimate(own: Intervals, others: list[Intervals], prior_strength: float = PRIOR_STRENGTH_HOURS) -> DemandEstimate:
    """Rate for one store from its own intervals, pooled toward other stores'."""
    prior = None
    pooled = [o for o in others if o.sale_intervals > 0]
    if pooled:
        prior = pooled_rate(np.concatenate([o.units for o in pooled]),
                            np.concatenate([o.weights for o in pooled]),
                            np.concatenate([o.censored for o in pooled]))
        if not prior:
            prior, pooled = None, []
    if prior is None and own.units.size:
        # No other store sells it: a weak prior on its own units per weighted hour
        # (sell-out intervals included, so it is positive whenever anything sold)
        # keeps a history of nearly all sell-outs from implying an unbounded rate.
        prior = pooled_rate(own.units, own.weights, np.zeros_like(own.censored))
    rate = None
    if own.units.size or prior is not None:
        fitted = fit_rates(own.units[None, :] if own.units.size else np.zeros((1, 0)),
                           own.weights[None, :] if own.units.size else np.zeros((1, 0)),
                           own.censored[None, :] if own.units.size else np.zeros((1, 0), dtype=bool),
                           prior_rate=None if prior is None else np.array([prior]),
                           prior_strength=prior_strength)[0]
        rate = None if not np.isfinite(fitted) else float(fitted)
    if pooled:
        source = "censored_poisson_pooled" if own.sale_intervals >= MIN_SALE_INTERVALS else "pooled_other_stores"
    else:
        source = "censored_poisson"
    return DemandEstimate(
        units_per_hour=rate,
        source=source,
        depletion_events=own.sale_intervals,
        history_hours=own.history_hours,
        censored_intervals=own.censored_intervals,
        in_stock_hours=own.in_stock_hours,
        pooled_stores=len(pooled),
        prior_units_per_hour=prior if pooled else None,
        ledger_consistent=own.ledger_consistent,
    )
