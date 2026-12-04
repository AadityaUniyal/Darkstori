# Darkstori roadmap

## The product, in one line

Every evening, Darkstori tells each dark store which batches of perishable stock
to mark down, by how much, and learns from what actually sold.

**User:** the store manager of a quick-commerce dark store that sells milk,
bread, produce and meat. **Problem:** stock expires overnight and is thrown
away; discounts are decided by feel, late, or not at all.

## Scope

Kept: the markdown queue, stock and expiry, results, stores and setup, and the
evidence for how pricing works. Everything else (expansion, competition, unit
economics, playbooks, dispatch, floor layout, picker terminal, packing QA) was
removed: each belonged to a different product and none had real data.

| Screen | Purpose |
|---|---|
| Tonight | Batches expiring within 24 h, a suggested price, the reason; apply or dismiss |
| Stock | Every batch per store with expiry, from the stock ledger |
| Results | Waste and recovered revenue over time, by store and by policy |
| Setup | Stores, the pricing policy per store, data connections (CSV, webhook) |
| Evidence | Forecast backtest, policy simulation, decision-queue latency |

## Why it is hard (and what we build for each part)

| Difficulty | What we build | Done when |
|---|---|---|
| Stock changes arrive from other systems, sometimes twice | Append-only stock ledger; ingestion keyed so a repeat changes nothing | Importing the same file twice leaves stock unchanged; on-hand is derived from events |
| Sold-out hours hide true demand | Demand model that treats a sold-out hour as "at least this much" | Backtest on a later period beats seasonal-naive; 80% intervals cover ~80% |
| Sales per item per store are sparse | Partial pooling across stores and items | Same backtest, per-segment errors reported |
| Price response is unknown | Pricing plan over remaining shelf life, with guardrails (floor price, max discount); small logged price variations inside guardrails | Every decision stores context, chosen price, policy version, and its probability |
| No clean A/B test | Shadow mode for the other policy; offline policy evaluation (IPS, self-normalised IPS, doubly robust), checked first in the simulator where the truth is known | Estimator recovers the simulator's true value within its interval |
| Prices must land once, before a deadline | Transactional apply with an outbox, retries, per-store local deadlines | Outbox delivery is idempotent under retry; deadline tests in store-local time |

## Order of work

1. Cut the extra modules (frontend, backend, tests).
2. Stock ledger and the Stock screen on real batches. Database: Neon Postgres,
   schema changes through Alembic, tried on a Neon branch before the main branch.
3. Decision logging with probabilities; shadow mode everywhere.
4. Demand model with sold-out correction; backtest.
5. Offline policy evaluation; Results and Evidence screens.
6. Real evidence: a public perishables dataset (check contents and licence first)
   and, if a store owner can be reached, a small pilot.
7. Write-up: README results table, limitations, a technical article.

## Honesty rules

- No number in the UI or docs that is not computed or measured; simulations say so.
- A request that fails never shows success.
- Results from observation are labelled "observed, not causal".

## Design direction: "the shelf label"

The UI borrows from the object the product actually changes: the shelf-edge
price label and the reduced-price sticker.

- Surfaces: label paper and ink, hairline rules, square corners; a night mode
  for the late shift.
- Colour: ink, paper, fresh teal for healthy stock, sticker coral for markdowns,
  amber for "act soon". No gradients-on-cards, no glass.
- Type: a condensed signage face for numbers and headlines, a clean grotesk for
  UI, a mono for codes and data, an italic serif for rare editorial accents.
- Motion: the landing page treats scroll as the clock (6 pm to midnight) while
  one crate ages, gets marked down and sells; app screens move quickly and
  quietly.
