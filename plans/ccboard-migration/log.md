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

### 2026-12-23 - phase 1 on FerretDB

tested 1eeb4b2 with synthetic data on isolated FerretDB 2.7.0. the scheduled backup task produced a verified 5,405-byte archive. restored 300 legacy entries, 285 messages and both configuration documents into separate databases. a missing weight blocked conversion. an interruption after 50 entries blocked a blind retry.

after a fresh restore, preview took 0.176 seconds and conversion took 1.468 seconds offline. verified all source rows, 200 post IDs, 550 votes after 100 collapses, aggregates, clean flags and 15 placeholders. concurrent auditor and watcher processing of the same vote with simulated Discord reads left three votes, three points and the original post ID. removed the temporary stack.

local verification yes, representative production restore no, authorized Discord rehearsal no. phase 1 remains open. preserve the last known good archive separately and verify a fresh production backup in isolation before cutover. these timings exclude production latency.

### 2026-12-23 - restored production snapshot, offline

used `2026-12-23_124415.tar.bz2` (SHA-256 `c6b07bfdf306fcbd8d4549d1720163f68db1d63000d5618ad2535cc6ae7911c1`) with local trunk 6af931b. both isolated FerretDB restores loaded 981,670 documents with zero failures. no connection to production or Discord. called the guarded converter directly with real repositories and simulated unavailable Discord fetches.

- one of two guilds held all 6,297 legacy entries. both CCBoard collections were empty. tested the original channel, all three configured emoji at +1 each, super bonus +1 and threshold 2 only on the copies. no historical emoji needed extra weights
- first preview took 40.63 seconds and paused preview took 6.22 seconds with identical counts. interrupted after 50 writes of complete entries. the guard refused a retry over the partial copy
- on the independent clean restore, paused preview took 44.27 seconds and apply took 68.69 seconds. budget extra time for live reads, validation and recovery. these local timings exclude gateway and bridge latency
- verified every source row remained unchanged, all 6,297 entries were clean, all 5,110 linked post IDs survived without duplication and all per-message scores and 18,818 active votes matched an independent calculation. 81 extra reactions collapsed, zero skipped. offline fallback created three placeholders (one linked) and left 29 reply snapshots unavailable
- one linked post has zero points. 56 unlinked entries qualify, including one of six originals flagged deleted in legacy storage. the copy itself publishes nothing. review these before any sync that could remove a post or republish deleted material. changing the super bonus to zero does not resolve these differences
- compared every original and reply snapshot to available stored documents. the zero-point linked post lacks an original snapshot. 107 entries include the credited author as a voter after reply attribution. nine linked entries have exactly two points and could drop below threshold if reconciliation removes that vote. 43 messages had collapsed votes. comparing first and last stored choices changes 79 votes' emoji but no point totals under the proposed weights. actual Discord ordering is unknown
- on a converted two-vote entry, held an auditor read while the watcher processed the same simulated third vote. verified serialization, three distinct active votes, three points and the original post ID. no live reads, reactions or posts. removed the isolated stack and extracted copies. the local ignored review file contains IDs and flags for 238 distinct entries, without message bodies

phase 1 stays open. review the flagged entries before reconciling, especially deleted originals and credited-author votes. verify the actual admin path and live behavior with an authorized controlled guild before production. take a fresh verified backup before any production changes.

checks - representative restore yes, offline conversion and interruption recovery yes, all entry and vote comparisons yes, offline contention yes, diff and scope yes, controlled Discord check no, production cutover no. application suite, lint, config, API and schema changes are n/a for this documentation-only update.

### 2026-12-23 - preserve posts below threshold

both board managers now use thresholds for creation and replacement. a score decrease or full reaction clear keeps the existing post and link. the earlier rehearsal's one zero-point link and nine marginal links can still change score on reconciliation.

the linked placeholder has a stored legacy total of three, no voter IDs and no archived source. its board embed exactly matches a different author's archived message 213 milliseconds later in the same channel. that message already has four stored voters and a separate linked post displaying four. both saved jump links agree with their respective rows. keep the four-vote row intact. review the older post separately before any regeneration or repair. matching text does not prove identical authorship. no live Discord verification or database edits.

checks - threshold regression coverage yes, offline four-voter backfill yes, full suite yes (1,390 passed), docs yes, diff review yes, new lint findings no, touched formatting yes. repository lint clean no (118 existing findings including six unchanged in the two handlers), repository formatting clean no (three unrelated files). new persistence operations, schema, config, commands, API and framework registration n/a.

### 2026-12-23 - manual review and exclusions

enriched the private 238-row list from the verified backup. 167 rows have linked posts and 71 do not. the operator approved excluding the older duplicate while retaining its historical post and the independent four-vote record. 237 decisions remain pending. the private files in `wip/` are local only. exported notes and decisions require review before applying the per-guild setting.

ran the exclusion filter and scoring logic offline on all 6,297 archived legacy rows. the proposed map excludes one row and leaves 6,296 entries, 5,109 linked posts, zero linked below threshold and 18,818 votes. this was a projection. repeat the guarded preview after review and before conversion. no production settings were saved.

checks - unit yes, component yes, integration yes (1,405 total), guild save and reload yes, admin validation and reload yes, stale pair refusal yes, watcher, discovery and cleanup protections yes, docs and diff review yes. reviewed 407 link targets and tested filtering and decision import/export with a simulated DOM. browser rendering and live Discord checks no. new lint or format findings no. repository-wide lint clean no (118 pre-existing findings including 34 in touched files), formatting clean no (three unrelated files). schema migration, new route, extension and slash command checks n/a. phase 1 remains open.

### 2026-12-23 - credited voters on bot replies

the operator clarified that a bot remains the displayed author and the person who triggered the reply gets credit. all 107 flagged voters matched the non-bot author of the stored reply target. conversion now skips the credited person's vote after deduplication in both preview and apply. no historical reactions or legacy rows were edited.

offline preview used the 6,297 archived legacy rows and a local snapshot fixture containing the archived authors and reply references. one exclusion, 6,296 included entries, 5,109 preserved links, 107 self-votes omitted, 18,711 projected votes and nine linked entries below threshold. 56 unlinked entries qualify. two original snapshots and eight bot reply targets remain unavailable. review the latter for potential credit and score changes after live fallback.

updated the private review files in place. 106 entries marked keep, one excluded and 131 pending. the overlapping collapsed-vote case remains pending. simulated browser tests verified decision import, export and note preservation. live browser and Discord checks remain outstanding.

checks - unit yes, component yes, integration yes (1,410 passed), stored scores and leaderboard credit yes, embed authorship yes, docs and diff review yes, touched lint and formatting yes. repository-wide clean no (118 existing lint findings and three unrelated format differences). new schema, config, commands, API and registration n/a. phase 1 remains open.

### 2026-12-23 - standalone bot posts

the operator identified all eight missing bot reply targets as standalone posts. keep their stars and links without personal credit. the private standalone list contains original message IDs for the guild setting `ccboard.standalone_bot_posts`. verify the list alongside exclusions before cutover. the offline preview with these settings reported eight reviewed standalone posts, zero unresolved bot credits, 18,711 votes and 5,109 linked posts. the private review now has 114 keep, one exclusion and 123 pending decisions. live settings are unchanged.

standalone bot posts remain in message rankings. they receive no personal leaderboard or sweep credit and interrupt streaks. tested the repository queries on isolated FerretDB with synthetic entries and removed the stack. checks - unit yes, component yes, integration yes (1,416 passed), FerretDB checks yes, guild reload yes, admin validation and reload yes, review file logic with simulated browser yes, docs and diff yes, new lint findings no, touched formatting yes. repository lint and formatting clean no (118 pre-existing findings and three unrelated format differences). new routes, schema migration and command registration n/a. live rehearsal no, phase 1 remains open.

### 2026-12-23 - independent posting thresholds and signed super reactions

the operator chose star +5, ccup +2 and ccdown -2 with a super bonus of one in the vote's direction. qualify at +6 or -6 independently. use net points for credit and message rankings. negative qualification is opt-in per guild. existing posts stay linked below both cutoffs.

offline preview of the same backup with the reviewed exclusion and standalone settings included 6,296 entries. 4,758 reached the positive cutoff, 154 more qualified only on negative votes and 11 reached both. 212 of 5,109 linked posts met neither cutoff. 15 unlinked entries qualify, including a deleted source. review before regeneration. the private review retained 114 keep, one exclusion and 123 pending decisions.

checks before commit - unit yes (1,247), component yes (172), integration yes (21), config roundtrip yes, admin validation and reload yes, regular and super pagination with real iterator and simulated HTTP yes, review import and links offline yes, docs and diff yes. touched formatting yes, new lint findings no. lint clean no (41 existing findings in edited files, 118 overall). repository formatting clean no (three unrelated files). new routes, command registration, schema migration and rollback n/a. live rehearsal, production changes and landing no. phase 1 remains open.

### 2026-12-23 - checkpointed conversion and linked edits

the operator requested progress, rate limiting and resume for conversion and linked-only regeneration. confirmed copies now run in the bot scheduler. linked regeneration is a separate explicit action after copy verification. it edits saved post IDs only and never queues general regeneration. `ccboard status` reads the latest checkpoint for the selected guild. keep one bot worker and verify it stopped before resuming a stale job.

local checks before commit - unit yes (1,260), component yes (175), integration yes (21), admin routes and signed bridge yes, CLI yes, scheduler yes, checkpoint ownership and replay yes. isolated FerretDB checks yes (four synthetic tests including interrupted conversion and edit-only resume, fixture removed). tests simulated Discord reads and edits. documentation, diff and touched formatting yes. new lint findings no. repository lint and formatting clean no (118 existing findings including the admin shell's do_EOF method, three unrelated format differences). new guild configuration, slash commands, config reload, schema migration and rollback tests n/a. production changes, Discord activity, deployment and remote landing no. phase 1 remains open for the authorized rehearsal.

### 2026-12-23 - forwarded messages

the operator identified a forward among the missing replies. the backup confirmed 15 such review rows. corrected the private labels, kept the seven with no other flags and left eight pending for other reasons. six missing reply flags remain. the review now has 121 keep, one exclusion and 116 pending. conversion and first tracking ignore stored forward references for reply lookup and credit. regeneration suppresses stale reply quotes and keeps the forwarded message footer.

checks before commit - unit yes (1,264), component yes (177), integration yes (21), offline embed rendering with the 15 stored snapshots yes, review import and link checks yes, docs and diff yes, touched formatting yes, new lint findings no. repository lint and formatting clean no (118 existing findings and three unrelated formatting differences). new config, admin routes, schema migration, decorator and command registration n/a. Discord activity, production changes and remote landing no. phase 1 remains open.

### 2026-12-23 - replies to board posts and displays

imported the operator's 238 review decisions and notes into the private review. 190 keep, 35 pending, seven excluded and six need work. verified the reported display vote was already on the original. a display in another channel does not establish a permanent post link. conversion and live tracking now resolve board references for quote rendering separately from credit and scoring.

checks before commit - unit yes (1,267), component yes (181), integration yes (21), offline rendering against the reported reply, display and original yes, review import, export and links yes. docs, diff and touched formatting yes. new lint findings no (six pre-existing in touched files). repository lint and formatting clean no (118 existing findings, three unrelated format differences). new config, routes, command registration and schema migration n/a. Discord activity, deployment and remote landing no. phase 1 remains open.

### 2026-12-23 - image-only originals missing from the backup

the operator identified an image-only message among the missing snapshots. CCBoard now uses the message serializer for fallback reads, including attachment metadata and embed images, with file archiving disabled. the private review keeps the entry pending until the original can be checked after conversion. it has no linked post.

checks before commit - unit yes (1,268), component yes (182), integration yes (21), simulated fetch through persisted snapshot and rendered embed yes, private review verification yes, docs and diff yes, touched formatting yes, new lint findings no. repository lint and formatting clean no (118 existing findings and three unrelated format differences). config, routes, command registration and schema migration n/a. actual image retrieval, Discord activity, deployment and remote landing no. phase 1 remains open.

### 2026-12-23 - linked accounts and second review import

imported the operator's second export and applied the subsequent clarification that the matching nicknames belong to separate people. no real accounts linked. the private review has 223 keep, seven excluded, eight needing work and none pending. the unchanged offline preview has 6,290 included entries, 18,706 reactions and 5,109 linked posts.

per-guild account links persist across reloads and affect conversion, live scoring, recounts, leaderboards and sweep streaks. original account IDs remain on snapshots and individual reactions. strongest absolute weight wins, then primary account, then lowest numeric ID for tied alternates. the enabled manager refreshes historical scores on link changes. verify the account map before a confirmed copy.

checks before commit - unit yes (1,283), component yes (184), integration yes (21), config reload roundtrip yes, admin save and validation yes, private review import and links yes, backup preview yes, documentation and diff yes. isolated FerretDB tests yes (three checks including relinking, removal and guild reload, fixture removed). touched formatting yes. new lint findings no. repository lint and formatting clean no (118 existing findings, 41 in touched files, three unrelated format differences). new routes, command registration and schema migration n/a. live Discord, deployment, production settings changes and remote landing no. phase 1 remains open.

### 2026-12-23 - reviewed conversion overrides

preview and confirmed conversion apply the same per-guild corrections before importing. resume verifies changes to the reviewed source rows, including merged duplicates. the legacy records stay intact. private review and settings files remain local.

offline preview of the 2026-12-23_124415 backup with three corrections yielded 6,288 entries from 6,297 legacy rows after seven exclusions and two merges. three overlapping votes counted once and one star was added. projected 18,704 reactions, 5,109 existing post links and 16 qualifying unlinked entries. two snapshots remain missing. verify the reply content for #146 and #199 and image for #217 during authorized live validation.

checks before commit - unit yes (1,300), component yes (196), integration yes (21), isolated FerretDB yes (14, fixture removed), guild config roundtrip yes, admin validation and reload yes, private review roundtrip and links yes (238 decisions, 414 links), backup preview yes, docs and diff yes, touched formatting yes, new lint findings no. repository lint and formatting clean no (118 existing findings, 21 in touched files, three unrelated formatting differences). new commands, decorators, routes and schema migrations n/a. live Discord, production changes, deployment and remote landing no. phase 1 remains open.

### 2026-12-24 - linked account rehearsal and bridge JSON requests

the operator reported ccboard off and starboard on. the production status request failed with 422 at the bot and 500 at the admin server. reproduced offline with the real bridge client and bot router. declaring the signed bytes as JSON fixed status, conversion preview, invalidation and reload in the regression test. production status remains unverified.

the private setup command now includes the operator's account pair. offline preview on the same backup yielded 6,288 entries, 18,700 imported reactions, 111 self-votes skipped, five linked votes suppressed, 5,109 linked posts and 16 qualifying unlinked entries. no live settings changed.

checks before commit - unit yes (1,345), component yes (196), integration yes (21), bridge request regression yes, private setup parsing and backup preview yes, docs and diff yes, touched formatting yes, new lint findings no. repository lint and formatting clean no (118 existing findings and three unrelated format differences). new commands, routes, schema and config fields n/a. live Discord, deployment and remote landing no.

### 2026-12-24 - changed post during production preview

the operator reported a 409. their read-only check found the expected unlinked sources for both merges. review item #159 now has a board post and the missing regular star. removed the redundant vote override from the prepared private settings and preserved the original rehearsal settings separately. using the backup with just these two reported changes gives 5,110 linked posts, 15 qualifying unlinked entries, two merges and no manual vote edits. production settings update and repeat preview remain pending.

the converter now reports each mismatched source, expected post and current post before writing. checks before commit - unit yes (1,346), component yes (196), integration yes (21), private fixture check yes, docs and diff yes, touched formatting and lint yes. repository lint and formatting clean no (118 existing findings, three unrelated format differences). new config, schema, API routes and commands n/a. live configuration changes, Discord access, push and deployment no.

### 2026-12-24 - production cutover and observation

operator results supersede the earlier pending status and override checks. the admin bridge returned status and the paused preview succeeded after the obsolete vote override was removed. the operator listed the 45 MB pre-cutover archive `2026-12-23_194817.tar.bz2`. its integrity check was not reported. the successful isolated restores used the earlier `124415` archive. the controlled Discord concurrency check remains unverified.

#### Attu Project

- both boards were off for the final preview. confirmed conversion matched the preview with 6,307 entries, 18,745 reactions, seven exclusions and two merges with three overlapping votes. no manual vote changes. 79 votes collapsed, five linked votes suppressed and 111 self-votes skipped. eight standalone bot posts reviewed, zero unresolved bot replies. apply fetched both missing snapshots and produced no placeholders
- 5,122 linked posts included 214 below threshold. 154 entries qualified on negative votes. 15 qualifying entries were unlinked. the linked edit pass stopped at 2,468 on an invalid embed. the operator subsequently reported 5,122 edits complete with zero changed targets, missing posts, forbidden edits or exclusions
- CCBoard went live with legacy Starboard off. star +5, ccup +2 and ccdown -2. super reactions add one in the vote direction. either side qualifies independently at six points in magnitude. net points determine credit. the final reported settings included the custom points emoji, two account links, three display names and shared leaderboard credit for poof_
- recovery initially treated existing displays as originals. disabling the board interrupted apply at 17/64 channels. the first cleanup removed 177 entries and deleted 17 posts. one unmatched live vote stopped deletion of the last duplicate. the next cleanup removed that entry after its post was already missing. totals were 178 duplicate entries and 18 published duplicates accounted for
- resumed apply finished 64/64 channels with 20,505 messages, 735 scanned, 172 untracked, 172 created, zero unavailable, 128 displays skipped and three channels skipped. creation counts include work before interruption and do not measure surviving posts. the final duplicate check found zero entries and zero published duplicates
- subsequent `ccboard regen` marked 6,315 entries dirty. the manager processes this queue separately. `ccboard status` still showed the completed recovery. the scheduler listed the manager, but queue completion and final publication counts remain unverified

#### jhn's Playground

the secondary guild had empty legacy settings. opening explicitly disabled legacy Starboard. the year lookup write persisted despite a bridge timeout. the operator then enabled CCBoard and verified current permissions with 33 passing, zero missing, zero unknown and 12 skipped. this is a new board with no reported historical conversion.

the operator reviewed 3,694 messages due under the proposed policy, then confirmed `30/90` retention and enabled intake by reading both settings back. the final permission check passed 33 checks with zero missing, zero unknown and 12 skipped. all eight history exclusions matched the saved channel IDs. the feature list confirmed CCBoard and year lookup on, legacy Starboard off. the preview count does not establish how many records the retention task removed. live posting, reactions and exclusion behavior remain unverified.

#### verification and landing

the recovery safeguards and cleanup landed via `2da8c2d` including `23fd444` and `2d0473b`. the manual auditor registration fix `c142939` passed 1,525 unit, 226 component and 21 integration tests. these commits are ancestors of local trunk and the tracked origin/trunk at `88f23f0` (91.1.1). deployment of that release is unverified. this update used operator output and local history only. phase 2 remains open and legacy retirement is blocked.

### 2026-12-25 - Attu posting interruption

the operator reported a missing post for original `1585867739191582900`. CCBoard was enabled, Starboard disabled and the manager running. the primary guild uses default intake. the stored reactions total +12 before any author or account filtering. the production queue was not inspected.

a local database reproduction placed 50 inaccessible linked entries ahead of one eligible message. three polls made zero delivery attempts until one slot freed up. the regression test verifies that three eligible entries now reach the sync step oldest first, all 50 restricted entries remain pending and an entry can sync when accessible again. after deployment, check the original and a fresh qualifying post before concluding that Attu has recovered. review any remaining inaccessible sources separately.

### 2026-12-25 - queue progress after the visibility fix

the operator confirmed the new build and reported two snapshots. dirty entries fell from 4,650 to 4,632 and linked edits fell from 3,453 to 3,435. unposted entries stayed at 1,197. original `1585867739191582900` remained dirty and unlinked with 12 positive points, net 12 and no previous sync. this confirms progress on edits while the original waited. it does not establish how many unposted entries qualify.

the new queue order and `ccboard backlog` still need production verification. after deployment, check for the missing post and compare the eligible counts over successive polls. do not start another regeneration for this check.

### 2026-12-28 - phase 3 opened

Operator waived remaining observation and live verification. Starting on trunk at 840bbd9. Retire legacy handlers, conversion, configuration and routes. Preserve stored data, post links and redirects. Cover automatic discovery and reconciliation in backfill. Baseline 1,830 offline tests, 110 lint findings and two Wiki example formatting differences.

### 2026-12-28 - phase 3 review and retrospective

- Behavior yes. Removed the legacy feature package, one-time converter, toggles, admin operations and command fallbacks. Kept historical data, links, exclusion IDs and display redirects. Existing checkpoints remain readable. Start fresh jobs for pre-retirement checkpoints because the old settings fingerprint is unavailable.
- Discovery yes. Message backfill ran only at startup. Added CCBoard checks there and in manual backfill, plus a recurring task processing up to one page per guild per minute over 30 days. Fresh manual recovery includes channels without prior board entries. New runs may take longer. A restart resets the automatic cursor.
- Reports yes. The requester changed the visibility requirement. Public blame reports include active voters and labeled stored links even for inaccessible sources. Discord controls access to linked content. Incomplete IDs show an unknown location. Supplied and original message checks, disabled mentions and invoker-only paging remain.
- Tests yes. 1,409 unit, 174 component and 21 integration tests passed. Removed obsolete legacy and conversion tests. Replaced conversion setup with direct CCBoard fixtures and isolated mutable guild entries. Covered six-star discovery, last vote removal, repeated scans, cursor rotation, guild access, fresh recovery and durable resume.
- Mock compensation yes. Offline tests exercise pycord command loading, followup routing, view controls and history pagination. Component tests use the development database. Discord transport remains mocked.
- Admin and configuration yes. Removed routes, feature controls and Playground opt-out. No added mutations, config fields, migrations, predicates or command extensions. Rollback and new-field plumbing not applicable.
- Documentation and reference review yes. README, Wiki 130afd2, maintenance guidance and backlog updated. Diff checks yes. New lint findings no. Ruff reports 105 existing diagnostics, down from 110, and two unchanged Wiki formatting examples. Changed Python files pass formatting.
- Operator observation and remaining live checks waived by request. No Discord interaction, data deletion, deployment or push. No remaining feature blockers.
