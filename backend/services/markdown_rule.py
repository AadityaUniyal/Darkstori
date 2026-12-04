"""Production markdown rule: recorded freshness -> discount.

Pure and dependency-free so the API (decision loop, resilience routes) and the
offline policy simulator (``backend/ml/markdown_policy_sim.py``) share one
definition. Changing it changes both.
"""

import math


def calculate_sigmoid_discount(freshness_score: float, steepness: float = 7.5, midpoint: float = 0.52) -> float:
    """Calculates continuous Sigmoid perishable salvage markdown rate."""
    if freshness_score >= 0.90:
        return 0.0
    # Sigmoid discount curve
    raw_discount = 1.0 / (1.0 + math.exp(steepness * (freshness_score - midpoint)))
    # Cap discount between 0.0 and 0.85 (max 85% markdown)
    return round(min(0.85, max(0.0, raw_discount)), 2)
