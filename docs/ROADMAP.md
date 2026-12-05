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
| Evidence | Forecast and demand-estimate backtests, policy simulation, off-policy evaluation, load test, each with caveats |

Each store's pricing policy is set in a panel on Tonight; storefront
connection settings open from the top bar.

## Why it is hard (and what each part needs)

| Difficulty | What to build | Done when | Status |
|---|---|---|---|
| Stock changes arrive from other systems, sometimes twice | Append-only ledger; ingestion keyed so a repeat changes nothing | Importing the same file twice leaves stock unchanged; on-hand is derived from movements | Done |
| Prices must land once, and the database and catalog must agree | Transactional apply with an outbox, signed delivery and retries | Delivery is idempotent under retry; a failed commit sends nothing | Done |
| Outcomes must feed back | Outcome posts sold and wasted units to the ledger; discounted sales kept out of the full-price rate | Stock after an outcome equals the reported remainder | Done |
| Sold-out hours hide true demand | Demand estimate that treats a sold-out hour as "at least this much" | Backtest on later periods beats the rate it replaces, with intervals | Done: −21.9 % Poisson deviance on 50,000 series over 8 origins; predictive-interval calibration not yet checked |
| Sales per item per store are sparse | Partial pooling across stores and items | Same backtest, cold-start errors reported | Partly: empirical-Bayes pooling across stores (−5.6 % deviance at cold start); not across items |
| Price response is unknown | Small logged price variations inside guardrails (floor price, max discount) | Every decision stores context, chosen price, policy version and its probability | Done: opt-in ε-exploration (deeper discounts only, ≤ 70 %, ε ≤ 0.3) with the propensity stored |
| No clean A/B test | Shadow policy; offline policy evaluation (IPS, self-normalised IPS, doubly robust), checked first in the simulator where the truth is known | The estimator recovers the simulator's true value within its interval | Done in simulation (doubly robust: 87–98 % coverage); the live endpoint waits for a store's real logged decisions |

## Next, in order

1. A pilot store's real sales and markdown outcomes with exploration on
   (ε = 0.1–0.2), so policy evaluation reads real decisions; the simulator
   says about 1,000 decisions give ±3 points.
2. A per-store hour-of-day demand profile once a store has a few weeks of
   sales, and a check that the demand estimate's intervals are calibrated.
3. A managed Redis, then more than one API worker.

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
