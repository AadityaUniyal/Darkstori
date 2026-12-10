"""The sandbox's Poisson draw terminates and stays unbiased for large means.

Inverting Poisson(λ) directly hung once exp(-λ) underflowed (λ above ~745),
which a deep simulated discount with high elasticity can reach.
"""

import random
import statistics

from backend.pipelines.seed_decision_sandbox import _poisson


def test_large_mean_terminates_with_the_right_mean_and_variance():
    rng = random.Random(7)
    draws = [_poisson(rng, 2000.0) for _ in range(400)]
    assert abs(statistics.mean(draws) - 2000) < 15
    assert 1500 < statistics.variance(draws) < 2600


def test_small_means_keep_their_random_stream():
    # One uniform per draw at λ <= 30, as before the fix, so seeded sandboxes are unchanged.
    rng_a, rng_b = random.Random(3), random.Random(3)
    for lam in (0.0, 0.4, 5.0, 30.0):
        _poisson(rng_a, lam)
        rng_b.random()
    assert rng_a.random() == rng_b.random()
