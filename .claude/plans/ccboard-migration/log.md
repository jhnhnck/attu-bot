# log - CCBoard migration

## 2026-12-21

phase 0 opened in the main checkout on trunk at 783a36c. no gate. verify preview and guarded conversion offline through the operator interfaces and document the cutover. no baseline suite run. legacy handlers live in nova_core/starboard/handlers.py. no reverse synchronization.

### phase 0 verification

the converter preview and apply paths share vote selection. the operator path requires an empty destination, both switches off, matching channel and weights for current and historical emoji. an interrupted write needs inspection. legacy backfill and recheck now honor the pause. recovery and recount use the signed router prefix once.

the first full run exposed test guild leakage from the new bridge test. isolating the guild list fixed it. the bridge, calendar and year checks passed together (84). the final offline run against development MongoDB passed all 1,205 unit, 158 component and 21 integration tests. the fixture covered preview parity, preserved links, skipped weights, interruption and repeat protection.

completion checklist

- behavior and offline tests including repository coverage - yes
- mock compensation and registered admin and signed bridge routes - yes
- new extension or predicates, schema migration, configuration fields, settings cache invalidation and reload - n/a. conversion writes board data only
- docs, backlog and runbook - yes
- diff and formatting of touched Python files - yes
- new lint findings or suppressions - no. all 16 findings on touched files match the parent by file, rule and message. repository baseline has 118 findings and three unrelated files need formatting
- local scope only - yes. no production backup, Discord calls, deployment, push or real guild conversion

phase 1 still needs an isolated restored copy, controlled guild and permission for Discord interactions. track backup evidence and live results independently. discovery and recount are bounded manual operations. no guarantee of full recovery.

phase 0 committed as 68f3d78. verified ancestry on local trunk with git merge-base --is-ancestor. no remote landing or operator run.

## 2026-12-23

phase 1 opened on local trunk at 321620c for the offline rehearsal. verified phase 0 ancestry. no representative backup in the workspace or legacy collection in dev MongoDB. use an isolated synthetic restore to check interruption, counts, points, links and contention. representative data and authorized Discord checks remain pending.

### phase 1 offline results

used the development MongoDB 8 service and a synthetic guild with six cases repeated 50 times. the scratch harness called `convert_guild` directly with real repositories. outbound connections were restricted to local MongoDB. Discord reads were simulated. no production backup or Discord activity.

- synthetic dump `ccboard_k6NlEHtG.archive` from `ccboard_k6NlEHtG_seed` at 01:53:30 UTC. restored with namespace remapping into separate empty `_partial` and `_clean` databases. each restore loaded 586 documents with zero failures, including 300 starboard rows, 285 messages and one guild config. verified source rows, settings and empty destinations
- used two emoji at one point each, super bonus one and threshold two. omitting the second weight exposed 150 unweighted reactions and blocked apply. the corrected preview took 0.093 s on the first restore and left both destination collections empty
- injected an interruption after 50 entries. confirmed 50 stored entries and a blocked retry. restored the untouched dump into the fresh target for recovery
- clean apply took 0.883 s. all 300 entries matched the expected per-user scores and aggregates. 550 votes survived after collapsing 100 duplicates, zero unweighted reactions remained and 15 unavailable originals became placeholders. all 200 linked post IDs were unique and unchanged. source rows were unchanged and no entries were dirty
- the fixture deliberately included 50 linked entries below threshold and 50 unlinked entries eligible for a future post. inspect the real guild's corresponding counts before allowing updates
- held the auditor inside the message lock while the watcher attempted the same new vote. released the simulated Discord read and verified three distinct active voters, three points and the same post ID. this checks database contention only. post publication, gateway delivery and live reaction pagination remain unverified

phase 1 remains in progress. the timings exclude live Discord and production database latency. repeat with a representative backup and an authorized controlled guild before judging the maintenance window or proceeding to phase 2.

checks - isolated synthetic restore yes, interrupted recovery yes, preview and stored data comparison yes, offline contention yes, representative restore no, authorized live verification no. application suite, code lint, schema changes, config changes and API changes are n/a for this plan-only record.

the three temporary rehearsal databases were removed after verification. the synthetic archive remains in the dev container at `/tmp/ccboard_k6NlEHtG.archive` for replay while the container exists.
