# CCBoard migration

## goals

- replace legacy starboard per guild while keeping the board channel, post links and /stars
- preview the conversion, rehearse on a copy and verify a backup before production changes
- resume interrupted copies and rate-limit edits to existing linked posts after verification
- observe CCBoard before retiring the legacy reader and writer

## non-goals

- reverse synchronization, automatic publication of unlinked history or a database engine change

## constraints

- no Discord activity without asking, no deployment or production restore without explicit authorization
- use the existing signed bridge and admin CLI. keep both listeners off while copying
- rehearse on FerretDB with a representative restore. the native MongoDB cutover is canceled
- take a fresh verified backup before changing production settings or data

## accepted risks

a restore loses database changes since the snapshot. recovery is best effort. Discord edits survive a database restore and the auditor only covers accessible messages in its scan scope. report gaps explicitly.

---

### phase 0 - preview and conversion controls

**scope:** map existing emoji and scoring rules, expose the converter through the admin API and CLI with a read-only default, require paused boards and preserve post IDs. document recovery and guard against overlapping conversions.

**dod:** offline tests exercise both modes, route validation, conversion results and preserved IDs. the runbook explains score differences, backup, interruption and recovery. stop if preview disagrees with stored results on a clean fixture.

**merge gate:** none

---

### phase 1 - rehearsal

**scope:** use an isolated copy and a controlled guild. verify restore, compare per-message totals, links, skipped votes and missing snapshots. exercise watcher and auditor concurrently with permission.

**dod:** record restore evidence, counts, elapsed time, exceptions, no duplicate posts or votes and evidence of recovery after an interrupted copy. revise before cutover if the window or coverage is insufficient.

**merge gate:** phase 0 on trunk, isolated copy available and permission for any Discord activity

---

### phase 2 - cutover and observation

**scope:** follow the feature runbook one guild at a time. back up, pause legacy processing, convert, verify, enable CCBoard alone and reconcile the gap. after approval, refresh linked posts only and review skipped edits. leave legacy records intact.

**dod:** record backup identity, settings, preview and actual counts, spot checks of links, commands, reactions and leaderboard behavior, reconciliation gaps and observation results. pause on discrepancies.

**merge gate:** rehearsal passed, explicit production and Discord authorization, backup verified before mutation

---

### phase 3 - retire legacy starboard

**scope:** move shared rendering helpers, remove legacy routing, handlers and configuration after all guilds switch. preserve historical backups. treat collection deletion as a separate destructive operation.

**dod:** no live legacy dependencies, /stars and CCBoard pass offline and operator checks, docs and backlog reflect retirement. retain fallback code if any guild still depends on it.

**gate revision 2026-12-28:** operator waived observation and live verification. retire now, with offline regressions and scheduled CCBoard discovery.

before removing the package, move rendering and jump-link parsing used by `ccboard/builder.py` and `ccboard/watcher.py`. account for the legacy repository and document imports in the watcher, converter, overrides and maintenance. remove the default-on feature flag together with its consumers, including the explicit opt-out in `playground open`. preserve existing board links and vote redirects.

## status

| phase | status |
|---|---|
| 0 - preview and conversion controls | closed in 68f3d78 |
| 1 - rehearsal | offline rehearsal passed, controlled Discord check unverified |
| 2 - cutover and observation | Attu converted and Playground enabled, remaining observation waived |
| 3 - retire legacy starboard | closed locally in `5ff084e` |

## historical observation checklist - 2026-12-24

Remaining unchecked items were waived by the operator on 2026-12-28. They are not recorded as passed.

see the [operator results](log.md#attu-project) for counts and exceptions. production proceeded before all rehearsal evidence was recorded. do not repeat conversion to fill those gaps.

- [x] Attu converted with both boards paused. linked edits completed. CCBoard enabled and legacy Starboard disabled at cutover
- [x] Attu recovery finished with three inaccessible channels. duplicate review returned zero after cleanup and resume
- [x] Playground uses a new board. CCBoard enabled, Starboard disabled and current permissions ready
- [ ] confirm the pre-cutover archive passed integrity checks. record the controlled watcher and auditor check or an explicit decision on the remaining rehearsal gap
- [ ] use `ccboard backlog` on Attu to verify qualifying posts and eligible edits drain. review blocked entries separately. inspect existing links, media and scores, and account for the 15 originally unlinked qualifying entries. review the three skipped channels for intended exclusions or outstanding recovery
- [ ] verify live reaction changes on originals and board posts during a controlled recheck. check one vote per linked person, shared leaderboard credit, streaks and the posted/unposted split in `/stars random` and `/stars lost`
- [x] Playground intake enabled with all eight exclusions and `30/90` retention confirmed by readback
- [ ] verify a permitted Playground post and its reactions. confirm excluded channels stay out of storage and the board
- [ ] record the observation period and final feature state for both guilds. check for recurring duplicates or unresolved edits before retiring legacy code

## 2026-12-28 release readiness

Ship. Local trunk includes implementation `5ff084e` and Wiki `130afd2`. No open blockers. Historical data remains in place. Production observation and Discord checks were waived. Publication and deployment remain pending. Publish the Wiki first when authorized.
