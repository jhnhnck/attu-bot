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
