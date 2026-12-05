# Darkstori roadmap

## The product, in one line

Every evening, Darkstori tells each dark store which batches of perishable stock
to mark down, by how much, and learns from what actually sold.

**User:** the store manager of a quick-commerce dark store that sells milk,
bread, produce and meat. **Problem:** stock expires overnight and is thrown
away; discounts are decided by feel, late, or not at all.

## Scope

Kept: the markdown queue, stock and its ledger, stores and their pricing
policy, data connections, and the evidence for how pricing works. Everything
else that earlier versions carried (site selection, competitor tracking, unit
economics, playbooks, dispatch, floor layout, picker terminal, packing QA) was
removed, and migration `011` dropped its tables: each belonged to a different
product and none had real data.

| Screen | Purpose |
|---|---|
| Tonight | Batches expiring within 24 h, a suggested price and its reasoning; apply, dismiss, record the outcome; results so far |
| Stock | Every batch per store with expiry and its movement ledger |
| Evidence | Forecast backtest, policy simulation, load test, each with caveats |

Each store's pricing policy is set in a panel on Tonight; storefront
connection settings open from the top bar.

## Why it is hard (and what each part needs)

| Difficulty | What to build | Done when | Status |
|---|---|---|---|
| Stock changes arrive from other systems, sometimes twice | Append-only ledger; ingestion keyed so a repeat changes nothing | Importing the same file twice leaves stock unchanged; on-hand is derived from movements | Done |
| Prices must land once, and the database and catalog must agree | Transactional apply with an outbox, signed delivery and retries | Delivery is idempotent under retry; a failed commit sends nothing | Done |
| Outcomes must feed back | Outcome posts sold and wasted units to the ledger; discounted sales kept out of the full-price rate | Stock after an outcome equals the reported remainder | Done |
| Sold-out hours hide true demand | Demand estimate that treats a sold-out hour as "at least this much" | Backtest on a later period beats seasonal-naive; 80 % intervals cover about 80 % | Next |
| Sales per item per store are sparse | Partial pooling across stores and items | Same backtest, per-segment errors reported | Later |
| Price response is unknown | Small logged price variations inside guardrails (floor price, max discount) | Every decision stores context, chosen price, policy version and its probability | Partly: policy and inputs are stored, probabilities are not |
| No clean A/B test | Shadow policy (done); offline policy evaluation (IPS, self-normalised IPS, doubly robust), checked first in the simulator where the truth is known | The estimator recovers the simulator's true value within its interval | Next |

## Next, in order

1. Log a propensity with every decision, so recorded outcomes can be used for
   off-policy evaluation.
2. Demand estimate with sold-out correction, backtested on a later period.
3. Off-policy evaluation of rule vs plan from logged decisions; a Results
   view by store and policy.
4. A pilot store's real sales and markdown outcomes, if one can be reached.

## Honesty rules

- No number in the UI or docs that is not computed or measured; simulations say so.
- A request that fails never shows success.
- Results from observation are labelled "observed, not causal".

## Design direction: "the shelf label"

The UI borrows from the object the product actually changes: the shelf-edge
price label and the reduced-price sticker.

- Surfaces: label paper and ink, hairline rules, square corners; a night mode
  for the late shift.
- Colour: ink and paper, sticker yellow reserved for markdown prices, amber for
  "act soon". No gradients on cards, no glass.
- Type: a condensed signage face for numbers and headlines, a clean grotesk for
  UI, a mono for codes and data.
- Motion: app screens change instantly and quietly; the landing page carries
  the only storytelling motion.
