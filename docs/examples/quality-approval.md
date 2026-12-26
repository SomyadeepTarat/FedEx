# Investigate and quarantine invalid order amounts

**Awaiting human approval** · `orders-1798285825/remediation-v1`

Prepared 2026-12-26 11:50:30 UTC for Orders data owner.
Dataset `analytics.hourly_revenue` · Component `aggregate_revenue`
High severity · Data quality

## Diagnosis

Negative amounts violated the nonnegative input contract and caused the job to reject the batch.

High confidence. Cited records `run:1798285830`, `run:1798285825`, `quality:1798285830`, `quality:1798285825`.

## Proposed action

Verify the sign convention with the producer. Propose isolating the affected records for correction and replay through the existing input-contract checks.

## Expected impact

Hourly revenue can refresh from validated orders. Quarantined orders may delay or revise affected totals.

## Risks

- Some negative amounts could represent legitimate refunds under a different contract.
- Excluding valid orders would understate revenue. Replaying twice could overstate it.

## Validation approach

- Confirm the contract and reconcile accepted and quarantined counts on isolated fixtures.
- Check totals, checkpoint continuity and idempotent replay before proposing a release.
- After a separately authorized change, require a successful publication and two fresh windows.

## Rollback considerations

**Trigger** · Unexplained changes in counts or revenue, missing refunds, or duplicate delivery.

Pause the proposed replay, retain quarantined inputs and the original checkpoint, and reconcile partial publications before any further release.

## Human review

A review decision is recorded separately. No remediation is applied.
