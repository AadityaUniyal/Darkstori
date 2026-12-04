/**
 * The freshness rule, ported from backend/services/markdown_rule.py so the
 * landing page can run the same rule the decision queue uses. The test in
 * src/tests/markdownRule.test.js pins it to values computed by the Python
 * version; if the backend rule changes, that test must change with it.
 */
export function freshnessDiscount(freshness, steepness = 7.5, midpoint = 0.52) {
  if (freshness >= 0.9) return 0;
  const raw = 1 / (1 + Math.exp(steepness * (freshness - midpoint)));
  return Math.round(Math.min(0.85, Math.max(0, raw)) * 100) / 100;
}

/** Suggested price for a batch, as the decision loop computes it. */
export function suggestedPrice(basePrice, freshness) {
  return Math.round(basePrice * (1 - freshnessDiscount(freshness)) * 100) / 100;
}
