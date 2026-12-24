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

**merge gate:** all guilds verified and observation complete

## status

| phase | status |
|---|---|
| 0 - preview and conversion controls | closed in 68f3d78 |
| 1 - rehearsal | in progress |
| 2 - cutover and observation | not started |
| 3 - retire legacy starboard | not started |
