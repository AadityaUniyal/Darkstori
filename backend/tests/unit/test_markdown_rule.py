"""Unit tests for the production freshness markdown rule."""

from backend.services.markdown_rule import calculate_sigmoid_discount


def test_fresh_produce_has_no_discount():
    assert calculate_sigmoid_discount(1.0) == 0.0
    assert calculate_sigmoid_discount(0.95) == 0.0
    assert calculate_sigmoid_discount(0.90) == 0.0


def test_midpoint_discount_is_fifty_percent():
    assert calculate_sigmoid_discount(0.52, steepness=7.5, midpoint=0.52) == 0.50


def test_severely_degraded_is_capped_at_85_percent():
    assert calculate_sigmoid_discount(0.10) == 0.85
    assert calculate_sigmoid_discount(0.0) == 0.85


def test_discount_rises_monotonically_as_freshness_drops():
    scores = [0.90, 0.80, 0.70, 0.60, 0.50, 0.40, 0.30, 0.20, 0.10, 0.0]
    discounts = [calculate_sigmoid_discount(s) for s in scores]
    assert discounts == sorted(discounts)


def test_discount_stays_within_bounds_for_any_input():
    for score in [-0.5, 0.0, 0.25, 0.50, 0.75, 1.0, 1.5]:
        assert 0.0 <= calculate_sigmoid_discount(score) <= 0.85
