# Pre-mortem - /stars find and /stars blame

**verdict:** green for planning. The probes below are scheduled, not executed.

### Risks

- [high] premise - a known display ID may have no channel. Phase 0 must round-trip an ID-only entry, resolve one source from a saved vote and leave another unknown without declaring a complete check.
- [high] integration - an original-only diff deletes redirected votes. Phase 1 must retain the 5 + 3 + 2 fixture before phase 2 enables writes.
- [high] dependency - one burst page can fail after normal voters were fetched. In phase 2 fail the second page and prove both missing voters and an existing conflicting vote survive.
- [high] operational - the manager can clear a dirty entry on a failed edit. In phase 2 inject an unavailable channel, retry after recovery and verify one post with the same ID.
- [medium] performance - slow reads across 20 displays can stall the watcher. In phase 1 simulate delayed pages plus a simultaneous vote. Bound the wait and require a partial result or retry if ownership changes.
- [medium] scope - guild reconciliation calls the same single-entry routine. In phase 2 run a no-change guild pass and prove it does not queue every linked post.
- [medium] expertise - the scoring helper returns weights keyed by person, losing the winning account ID. In phase 3 test equal and opposite signed weights on two linked accounts and verify the indicated winner against the shared tie-breaker.

### Walking-skeleton check

Phase 0 checks storage and projection offline. Phase 1 exercises the link, persisted source mapping, mocked reaction pages, score projection and manager eligibility before writes. Include a sample blame row from each physical source. Stop expansion if a missing channel can erase a vote.

### Phase-order revisions

Inventory display locations before replacing recheck. Verify uncertain-source behavior before allowing publication.

### Definition-of-done additions

- Phase 1 checks missing channel data and bounded fan-out under concurrent reactions.
- Phase 2 separates explicit refresh from routine reconciliation and proves retry behavior.
- Phase 3 requires visibility filtering and a shared account winner projection.
