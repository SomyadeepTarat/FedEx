# Update the revenue aggregation field mapping

**Awaiting human approval** · `orders-1798285760/remediation-v1`

Prepared 2026-12-26 11:49:25 UTC for Revenue aggregation owner.
Dataset `analytics.hourly_revenue` · Component `aggregate_revenue`
High severity · Schema / data contract

## Diagnosis

The job still queried amount_cents after the input schema exposed total_cents.

High confidence. Cited records `run:1798285760`, `schema:2`, `window:1798285760`.

## Proposed action

Confirm the producer contract for total_cents, then propose a reviewed consumer change to read total_cents for the affected schema version. Keep raw.orders unchanged.

## Expected impact

aggregate_revenue can publish analytics.hourly_revenue again after the mapping is corrected. Hourly revenue consumers may see revised totals for affected hours if pending orders are reconciled.

## Risks

- A field with different currency units or semantics can produce incorrect totals.
- Replaying pending orders may duplicate revenue or omit late arrivals.
- Consumers using an older producer schema may still require the original mapping.

## Validation approach

- Verify the field type, currency units and meaning against the producer contract.
- Replay identical synthetic fixtures in isolation. Check counts and sum in cents, including late, duplicate and previously processed orders.
- For a future separately authorized change, require a successful publication, reconciled hourly totals and two consecutive fresh windows.

## Rollback considerations

**Trigger** · A failed publication, unexpected row counts or any unexplained totals mismatch.

Keep the previous consumer revision and the pre-change checkpoint available. If reverting the mapping would make the new schema unreadable, pause publication. Reconcile any partially published hours and restore a compatible producer/consumer pair before replaying pending rows.

## Human review

A review decision is recorded separately. No remediation is applied.
