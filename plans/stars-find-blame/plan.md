# /stars find and /stars blame

Planned 2026-12-27 against `9c6d917` and local Wiki `7312e0c`. Work is isolated on `feature/stars-find-blame`. Merge only at the end.

## User experience

Both commands take a full Discord message link. Accept an original, a linked board post or a recorded `/stars random` or `/stars lost` display. Resolve to the same original before reading or writing votes. Replace `/stars recheck` in the existing group.

- `/stars find` leads with the existing board link, even if an incomplete check prevents repair. Reconcile votes and totals, then request a manager refresh for a linked post even when the vote diff is empty. This repairs stale rendering without changing the original snapshot. For an unposted entry, queue creation only if eligible. Never promise an edit has completed or invent a link while queued.
- `/stars blame` reads active records without fetching reaction lists, backfilling, changing scores or queueing publication. Show the tracked account and the physical location of each reaction. Include the net score and distinguish tracked reactions from counted votes.
- Examples use illustrative IDs and times. Render links as clickable, preview-suppressed Discord jump URLs.

```text
https://discord.com/channels/1/2/3
8 points · 2 votes added · post refresh queued

⭐ +3 · <https://discord.com/channels/1/4/5> · <@6> · tracked at <t:1798389657:f>
👎 -1 · <https://discord.com/channels/1/2/3> · <@7> · tracked at <t:1798389690:f>
```

Proposed defaults are highest signed value first, private blame results, and public successful find responses only when the destination is safe to disclose. Never ping voters. Keep legacy-only guilds on the existing legacy backfill path under the new find name. Explain privately when blame lacks CCBoard records. Respect both disabled switches. These are design assumptions, not confirmed preferences.

## Decision

A command wrapper around the existing auditor is small but leaves original-only reconciliation able to erase redirected votes. Replaying watcher events for every source can trigger reaction removals and make the last source scanned win. Use a shared source-aware reconciliation path in `apps/bot/nova_core/ccboard/` for the command and auditor, with a separate read-only projection for blame. Reuse watcher ownership, intake and scoring rules. Keep regeneration in the manager. No new worker, bulk repair, automatic Discord reaction removal or replacement of stored snapshots.

| Phase | Status | Depends on | Observable outcome |
|---|---|---|---|
| 0. Display locations | closed in `92e039b` | none | new displays round-trip with channels and old vote sources recover missing locations |
| 1. Resolve and inventory | closed in `414f0e2` | 0 | three links yield the same original and source inventory in an offline round trip |
| 2. Reconcile and find | closed in `ff90336` | 1 | find returns a board link and the manager consumes a safe refresh |
| 3. Explain votes | closed in `5db31ac` | 1 and 2 | blame lists tracked rows in stable order without writes or mentions |

## 0. Display locations

- Save the actual response channel ID and message ID for both random and lost. Keep the indexed `display_message_ids` and add bounded, self-identifying pairs in the same atomic update. Keep 20 recent displays, including during conversion reruns. Old documents default to no pairs. No positional joins, schema bump or bulk migration.
- Build a read-only source inventory. Use the original channel, configured board channel, recorded pairs and matching guild/entry vote sources. Historical display IDs can recover channels from active or removed votes. Include active vote sources beyond the cap. Treat conflicting or missing channels as unresolved. Recovery supplies candidates for phase 1 verification, never proof of ownership. No guessed channels or destructive cleanup.
- **Exit check** - exercise command response to MongoDB to source inventory offline. Resolve three links with existing redirects, project five original, three board and two display votes and check manager eligibility without writing during the read. Test mixed old/new documents, missing evidence, conflicts, conversion and eviction. No live checks or changes to recheck in this phase.

## 1. Resolve and inventory

- Trace `commands/stars.py`, `ccboard/watcher.py` redirect and entry creation, `documents.py`, `repositories.py` and the shared models. Validate guild, actual channel/message pairing, caller visibility and intake for the supplied target and original. Recheck ownership under the original's lock. Reject loops, ambiguous mappings and unowned bot copies, including Components V2 headers. Never seed a nested board entry.
- Inventory the original, current board post, known displays and physical source pairs from active votes. Deduplicate by channel and message. Verify copies belong to that original before counting them. Do not infer a display's channel from the original or from where find was invoked.
- Extend phase 0 recovery with verified input links and saved messages. Mark unresolved locations partial and never scan unrelated channels.
- **Exit check** - use dev MongoDB and offline Discord fixtures to pass original, board and display links through resolution, a dry-run source read, vote projection and manager selection on a disposable fixture. Seed five original votes, three board votes and two display votes from distinct users. Expect ten retained and no dry-run writes. Render one sample blame row per source. Simulate 20 delayed displays and a concurrent vote, with bounded waits and a retry or partial result on changed ownership. Cover source-only votes beyond the cap, missing channels, mismatched ownership and forbidden links.

## 2. Reconcile and find

- Replace the original-only comparison in `ccboard/auditor.py` for single-entry and guild callers. Keep dry runs side-effect free. Share resolution with find without giving routine audits the command's forced refresh. Defer promptly, bound per-source work and reuse normal and burst pagination. Serialize by original with the watcher and manager. Avoid recursive locking or double backfill through `_ensure_entry`.
- For an eligible untracked original, fetch and validate it, reconcile current configured votes and recover the snapshot and reply context once. Avoid creating records for arbitrary empty links. Preserve existing snapshots. Handle deleted originals, blocked sources and legacy numeric totals lacking voter IDs without converting unknowns into zeroes.
- Compare each physical source with its own stored rows. Only remove a vote when its source was completely checked and the reaction is absent or definitively invalid. On missing access, partial pagination or an unresolved location preserve unverified rows, including against conflicting replacements. Report partial coverage and suppress new publication on uncertain eligibility. Preserve the stored source and time of matching votes. Record the actual observed source and observation time for recovered votes.
- Apply configured weights, super reactions, bot and credited-author exclusions. Prefer a still-valid tracked reaction per account across copies. If no tracked winner survives, use a documented deterministic fallback independent of fetch order and flag ambiguity. Keep linked accounts' rows and use `GuildCCBoard.counted_votes` and `vote_totals` for one contribution per person. Recompute net and positive totals even on an empty diff. Confirm reruns converge after interrupted writes.
- Lead with the verified board link. Distinguish inaccessible links from confirmed missing posts, partial results, below threshold, queued creation and paused publication. Exercise the existing 60-second settlement window with controlled time. Use the existing manager's dirty state, settlement, ordering and missing-post recovery. Coalesce repeated requests without resetting real reaction times, starving pending work, duplicating sweep announcements or creating another post. Preserve queued work on transient delivery failure. Do not send a second post from the command.
- **Exit check** - replay phase 1 through the command and manager. Remove one board vote and retain nine. Make that source unreadable and instead retain ten with a warning. Restore a missing eligible original entry, repair stale totals with identical rows, and refresh an unchanged linked post exactly once across overlapping requests. Verify a deleted link, both score thresholds, linked ties, vote changes during collection, manager retry, no-op audit, disabled and legacy guilds. Confirm the menu replaces recheck and old callbacks are gone.

## 3. Explain votes

- Read active rows through the reaction repository for the resolved entry. Show emoji, signed stored points, normal or super where relevant, physical jump link, actual reacting account and Discord-localized `<t:reacted_at:f>`. Label as tracked time because migration and backfill can only record observation time. Show unavailable time or location honestly. Do not substitute the original for an unknown physical source.
- Sort descending by signed stored value, then tracked time and account ID. Extract the winning account IDs from the shared scoring helper while preserving its existing totals contract. Mark linked-account rows excluded from scoring using the same winner selection as the scorer, including equal-weight ties. Explain any discrepancy between stored totals and the current projection without mutating either. Exclude removed rows.
- Check caller visibility before exposing each source, voter or total. Withhold inaccessible details and label incomplete output. Use `discord.AllowedMentions.none()`, suppress link previews and paginate within Discord limits with invoker checks and timeout cleanup. Give separate empty, unknown and disabled responses.
- **Exit check** - after find, verify exact row order and physical links across all three locations, equal signed weights, negative votes, linked accounts, missing metadata, removed votes and multiple pages. Check serialized mentions, timestamp formatting, hidden channels and unauthorized pagination. Assert no reaction enumeration, repository mutation or manager queue change on blame.

## Completion and release

For each phase run unit and component regressions, the full offline suite via `uv run python scripts/run_tests.py`, Ruff lint and format checks, and compare existing debt. Exercise real pycord registration, menu sync and serialization where callbacks hide behavior. Cover new predicates both ways. Update README and Wiki architecture, CCBoard and legacy starboard specs, dates and relevant backlog references with the commands. Check Wiki trunk first. Commit Wiki locally and stage the pointer. Publish Wiki before sharing the parent only with explicit permission.

Record local verification, commit, landing and operator results separately. No separate deployment between phases is required. No Discord interaction, push or deployment is authorized by this plan. If authorized later, the operator can verify a controlled original, board and display with known votes, capture the returned post ID before and after refresh, and compare blame rows with physical reactions without pinging anyone.

## 2026-12-28 readiness

Ship. All four phases passed local verification. No feature blockers or deferred fixes. Offline tests cover Discord interactions through fixtures. Live operator verification remains unperformed. Local trunk includes the feature and Wiki commits. Both remain unpublished. Publish the Wiki before sharing the parent commit once authorized.
