import { describe, it, expect } from 'vitest';
import { freshnessDiscount, suggestedPrice } from '../lib/markdownRule';

// Reference values computed with backend/services/markdown_rule.py.
const CASES = [
  [1.0, 0.0, 40.0], [0.9, 0.0, 40.0], [0.89, 0.06, 37.6], [0.75, 0.15, 34.0],
  [0.6, 0.35, 26.0], [0.52, 0.5, 20.0], [0.4, 0.71, 11.6], [0.2, 0.85, 6.0], [0.0, 0.85, 6.0],
];

describe('freshness rule matches the backend', () => {
  it.each(CASES)('freshness %f → discount %f, ₹40 → ₹%f', (freshness, discount, price) => {
    expect(freshnessDiscount(freshness)).toBeCloseTo(discount, 10);
    expect(suggestedPrice(40, freshness)).toBeCloseTo(price, 10);
  });
});
